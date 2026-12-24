#include "runner.hpp"
#include <QtWidgets>
#include <QUrl>
#include <QMimeData>
#include <QStandardPaths>
#include <QSettings>
#include <QCommandLineParser>
#include <QTextStream>
#include <QTimer>
#include <QLockFile>
#include <functional>
#include <cmath>

namespace {
QString appFile(QString name) {return QDir(QCoreApplication::applicationDirPath()).filePath(name);}
QString ffmpegDefault(){auto p=appFile("ffmpeg.exe");return QFileInfo::exists(p)?p:QStandardPaths::findExecutable("ffmpeg");}
struct Window final: QMainWindow {
    QSettings settings;
    Runner runner;
    QTimer queueSave; QWidget* config=nullptr; QPushButton *up,*down,*again;
    bool dirty=false;
    QListWidget* list=new QListWidget;
    QLineEdit *out,*swift,*umxl,*demucs,*ffmpeg;
    QComboBox *mode=new QComboBox,*backend=new QComboBox,*device=new QComboBox,*grid=new QComboBox;
    QDoubleSpinBox *lo,*hi,*conf,*hold,*minMs,*velocity;
    QSpinBox *transpose,*tempo,*bend;
    QLabel *progress=new QLabel;
    QProgressBar *bar=new QProgressBar;
    QPushButton *start,*stop,*add,*retry,*clear;
    bool running=false, stopping=false, closing=false, closePrompt=false;
    QListWidgetItem* item=nullptr;
    enum{File=Qt::UserRole,State,Detail};
    explicit Window(){
        setWindowTitle(QStringLiteral("VOCAL2MIDI 3.2.0 · 原生转写"));resize(900,700);setAcceptDrops(true);
        auto central=new QWidget;setCentralWidget(central);auto page=new QVBoxLayout(central);
        auto headline=new QHBoxLayout;page->addLayout(headline);
        auto title=new QLabel(QStringLiteral("<h2>VOCAL2MIDI</h2>"));headline->addWidget(title);headline->addStretch();
        auto licences=new QPushButton(QStringLiteral("关于 / 第三方许可"));headline->addWidget(licences);
        connect(licences,&QPushButton::clicked,this,[this]{
            QMessageBox msg(QMessageBox::Information,QStringLiteral("VOCAL2MIDI / 第三方许可"),
              QStringLiteral("应用源码为 MIT。Qt 6 核心/GUI/Widgets 动态库按 LGPLv3 使用。随精简音频包提供的 FFmpeg 独立解码程序基于 LGPL 2.1 或后续版本；不将 FFmpeg 库链接进应用。UMX-L 模型为 CC BY-NC-SA 4.0（非商业、署名、相同方式共享），独立于应用源码许可。包内 THIRD-PARTY-NOTICES.txt、licenses 及对应源码资产说明再分发和动态库/解码器替换方法。"),
              QMessageBox::Ok,this);
            msg.setTextFormat(Qt::PlainText);
            auto detail=msg.addButton(QStringLiteral("查看本地许可说明"),QMessageBox::ActionRole);
            detail->setEnabled(QFileInfo(appFile("THIRD-PARTY-NOTICES.txt")).isFile());
            msg.exec();
            if(msg.clickedButton()==detail)QDesktopServices::openUrl(QUrl::fromLocalFile(appFile("THIRD-PARTY-NOTICES.txt")));
        });
        auto tabs=new QTabWidget;page->addWidget(tabs);
        auto queue=new QWidget;auto layout=new QVBoxLayout(queue);tabs->addTab(queue,QStringLiteral("转换队列"));
        auto tools=new QHBoxLayout;layout->addLayout(tools);
        auto button=[&](const QString& label,auto action){
            auto b=new QPushButton(label);tools->addWidget(b);connect(b,&QPushButton::clicked,this,action);return b;};
        add=button(QStringLiteral("添加音频…"),[this]{
            const auto files=QFileDialog::getOpenFileNames(this,QStringLiteral("选择音频"),{},QStringLiteral("音频 (*.wav *.mp3 *.flac *.m4a *.aac *.ogg *.opus *.wma);;所有文件 (*)"));
            for(const auto& f:files)enqueue(f);
        });
        clear=button(QStringLiteral("移除选中"),[this]{for(auto row:list->selectedItems())if(row!=item)delete list->takeItem(list->row(row));});
        retry=button(QStringLiteral("重试失败项"),[this]{for(int n=0;n<list->count();++n){auto x=list->item(n);if(x->data(State).toInt()==3)state(x,0);}});
        up=button(QStringLiteral("上移"),[this]{moveSelected(-1);});
        down=button(QStringLiteral("下移"),[this]{moveSelected(1);});
        again=button(QStringLiteral("重新转换"),[this]{for(auto x:list->selectedItems())if(x->data(State).toInt()!=1)state(x,0);});
        tools->addStretch();
        connect(list->model(),&QAbstractItemModel::rowsRemoved,this,[this]{scheduleSave();});
        list->setSelectionMode(QAbstractItemView::ExtendedSelection);layout->addWidget(list);
        layout->addWidget(new QLabel(QStringLiteral("拖入音频，按列表顺序处理。双击条目可查看结果或错误。")));
        connect(list,&QListWidget::itemDoubleClicked,this,[this](QListWidgetItem* row){
            auto d=row->data(Detail).toString();if(row->data(State).toInt()==2){
                if(QFileInfo(d).isDir())QDesktopServices::openUrl(QUrl::fromLocalFile(d));
                else QMessageBox::warning(this,QStringLiteral("输出目录"),QStringLiteral("此结果目录已不存在，可以选择条目后重新转换。"));
                return;
            }
            if(!d.isEmpty()){
                QMessageBox msg(QMessageBox::Information,QStringLiteral("任务详情"),d,QMessageBox::Ok,this);
                msg.setTextFormat(Qt::PlainText);msg.exec();
            }
        });
        auto cfg=new QWidget;config=cfg;auto form=new QFormLayout(cfg);auto sc=new QScrollArea;sc->setWidgetResizable(true);sc->setWidget(cfg);tabs->addTab(sc,QStringLiteral("模型与参数"));
        auto path=[&](QString key,QString title,QString def,bool folder){
            auto row=new QWidget;auto l=new QHBoxLayout(row);l->setContentsMargins(0,0,0,0);
            auto edit=new QLineEdit(settings.value(key,def).toString());l->addWidget(edit);auto browse=new QPushButton(QStringLiteral("浏览…"));l->addWidget(browse);
            connect(browse,&QPushButton::clicked,this,[this,edit,title,folder]{
                auto s=folder?QFileDialog::getExistingDirectory(this,title,edit->text()):QFileDialog::getOpenFileName(this,title,edit->text());
                if(!s.isEmpty())edit->setText(s);
            });
            connect(edit,&QLineEdit::textChanged,this,[this,key](auto v){settings.setValue(key,v);});
            form->addRow(title,row);return edit;};
        out=path("output",QStringLiteral("输出目录"),QStandardPaths::writableLocation(QStandardPaths::MusicLocation)+"/VOCAL2MIDI",true);
        swift=path("swift",QStringLiteral("SwiftF0 模型"),appFile("models/swiftf0.onnx"),false);
        // Keep old Demucs preference under its original key. Never treat a legacy model
        // pathname as the new UMX-L model. The independent backend choice defaults to UMX-L.
        umxl=path("umxlModelV1",QStringLiteral("UMX-L 人声模型（默认）"),appFile("models/umxl-vocals-core.onnx"),false);
        demucs=path("demucs",QStringLiteral("Demucs 研究模型（自行提供）"),{},false);
        ffmpeg=path("ffmpeg",QStringLiteral("FFmpeg 音频解码器"),ffmpegDefault(),false);
        ffmpeg->setToolTip(QStringLiteral("可使用随包精简解码器，或自行选择可信本地 ffmpeg.exe；不自动联网下载安装。"));
        auto combo=[&](QComboBox* box,const char* key,QString label,QStringList names){
            box->addItems(names);box->setCurrentIndex(qBound(0,settings.value(key,0).toInt(),box->count()-1));form->addRow(label,box);
            connect(box,&QComboBox::currentIndexChanged,this,[this,k=QString(key)](int v){settings.setValue(k,v);});};
        combo(mode,"mode",QStringLiteral("输入类型"),{QStringLiteral("混音：先分离人声"),QStringLiteral("纯人声：直接转写")});
        combo(backend,"backendV1",QStringLiteral("混音分离后端"),{QStringLiteral("UMX-L（快速、默认）"),QStringLiteral("Demucs（研究兼容）")});
        combo(device,"device",QStringLiteral("推理设备"),{"CPU",QStringLiteral("CUDA（需要 GPU 版 ORT）"),QStringLiteral("自动（CUDA 不可用则 CPU）")});
        auto modelFields=[this]{
            const bool mix=mode->currentIndex()==0;
            backend->setEnabled(mix);
            umxl->parentWidget()->setEnabled(mix&&backend->currentIndex()==0);
            demucs->parentWidget()->setEnabled(mix&&backend->currentIndex()==1);
        };
        connect(mode,&QComboBox::currentIndexChanged,this,modelFields);
        connect(backend,&QComboBox::currentIndexChanged,this,modelFields);
        modelFields();
        combo(grid,"grid",QStringLiteral("量化"),{QStringLiteral("关闭"),"1/4","1/8","1/16","1/32"});
        auto number=[&](QString key,QString label,double a,double b,double d,double step){
            auto box=new QDoubleSpinBox;box->setDecimals(3);box->setRange(a,b);box->setSingleStep(step);box->setValue(settings.value(key,d).toDouble());form->addRow(label,box);
            connect(box,&QDoubleSpinBox::valueChanged,this,[this,key](double v){settings.setValue(key,v);});return box;};
        auto integer=[&](QString key,QString label,int a,int b,int d){
            auto box=new QSpinBox;box->setRange(a,b);box->setValue(settings.value(key,d).toInt());form->addRow(label,box);
            connect(box,&QSpinBox::valueChanged,this,[this,key](int v){settings.setValue(key,v);});return box;};
        lo=number("fmin",QStringLiteral("最低频率 Hz"),47,1990,70,5);
        hi=number("fmax",QStringLiteral("最高频率 Hz"),50,2093.75,900,5);
        conf=number("confidence",QStringLiteral("发声置信度"),0,1,.3,.05);
        hold=number("hold",QStringLiteral("音高保持 / 切分 (ms)"),0,120,30,2);
        minMs=number("min",QStringLiteral("最短音符 (ms)"),1,1000,50,5);
        velocity=number("velocity",QStringLiteral("最小力度比例"),0,.95,0,.05);
        transpose=integer("transpose",QStringLiteral("移调（半音）"),-24,24,0);
        tempo=integer("tempo",QStringLiteral("速度 BPM"),40,240,120);
        bend=integer("bend",QStringLiteral("弯音范围（半音；0 关闭）"),0,24,0);
        auto bottom=new QHBoxLayout;page->addLayout(bottom);bottom->addWidget(progress,1);bottom->addWidget(bar);
        start=new QPushButton(QStringLiteral("开始队列"));stop=new QPushButton(QStringLiteral("取消并停止队列"));bottom->addWidget(start);bottom->addWidget(stop);
        connect(start,&QPushButton::clicked,this,[this]{if(running)return;if(hi->value()<lo->value()*std::pow(2093.75/46.875,1./94)){QMessageBox::warning(this,QStringLiteral("频率范围"),QStringLiteral("最低与最高频率至少需要覆盖一个 SwiftF0 音高区间"));return;}stopping=false;running=true;controls();next();});
        connect(stop,&QPushButton::clicked,this,[this]{stopping=true;runner.cancel();});
        runner.status=[this](QString v){progress->setText(v);};
        runner.done=[this](bool ok,QString msg){
            if(item){state(item,ok?2:3,msg);item=nullptr;}
            if(closing){QTimer::singleShot(0,this,[this]{close();});return;}
            QTimer::singleShot(0,this,[this]{next();});};
        queueSave.setSingleShot(true);queueSave.setInterval(400);
        connect(&queueSave,&QTimer::timeout,this,[this]{saveQueue();});
        auto history=settings.value("queueV1").toList();
        for(const auto& v:history){
            const auto m=v.toMap();if(m.value("file").toString().isEmpty())continue;
            auto x=new QListWidgetItem(list);x->setData(File,m.value("file"));
            auto s=m.value("state").toInt();if(s!=2&&s!=3)s=0;
            state(x,s,m.value("detail").toString());
        }
        dirty=false;queueSave.stop();
        controls();progress->setText(QStringLiteral("准备就绪"));
    }
    void scheduleSave(){dirty=true;if(!queueSave.isActive())queueSave.start();}
    void saveQueue(){
        if(!dirty)return;
        QVariantList entries;
        for(int i=0;i<list->count();++i){
            auto x=list->item(i);QVariantMap m;
            m["file"]=x->data(File);m["state"]=x->data(State);m["detail"]=x->data(Detail);entries+=m;
        }
        settings.setValue("queueV1",entries);dirty=false;
    }
    void moveSelected(int direction){
        if(running)return;
        int n=list->currentRow(),target=n+direction;
        if(n<0||target<0||target>=list->count())return;
        auto x=list->takeItem(n);list->insertItem(target,x);list->setCurrentItem(x);scheduleSave();
    }
    void enqueue(const QString& file){
        if(!QFileInfo(file).isFile())return;
        auto x=new QListWidgetItem(list);x->setData(File,QFileInfo(file).absoluteFilePath());state(x,0);
    }
    void state(QListWidgetItem* x,int s,QString msg={}){
        const QStringList labels{QStringLiteral("待处理"),QStringLiteral("处理中"),QStringLiteral("完成"),QStringLiteral("失败 / 取消")};
        scheduleSave();x->setData(State,s);x->setData(Detail,msg);x->setToolTip(msg.isEmpty()?x->data(File).toString():msg);
        x->setText(labels[s]+"   "+x->data(File).toString());
    }
    void controls(){start->setEnabled(!running);stop->setEnabled(running);retry->setEnabled(!running);up->setEnabled(!running);down->setEnabled(!running);again->setEnabled(!running);config->setEnabled(!running);bar->setRange(0,running?0:1);bar->setValue(0);}
    void next(){
        if(!running||runner.active()||closePrompt||closing)return;
        item=nullptr;if(!stopping)for(int n=0;n<list->count();++n)if(list->item(n)->data(State).toInt()==0){item=list->item(n);break;}
        if(!item){running=false;controls();progress->setText(stopping?QStringLiteral("队列已停止"):QStringLiteral("队列已结束"));return;}
        state(item,1);JobOptions o;o.output=out->text();o.swift=swift->text();o.umxl=backend->currentIndex()==0;o.separationModel=o.umxl?umxl->text():demucs->text();o.ffmpeg=ffmpeg->text();
        o.engine=appFile("vocal2midi_native.exe");o.mix=mode->currentIndex()==0;
        auto flag=[&](const char* key,double v){o.flags<<key<<QString::number(v,'g',12);};
        flag("--fmin",lo->value());flag("--fmax",hi->value());flag("--confidence",conf->value());
        flag("--hold-ms",hold->value());flag("--min-ms",minMs->value());flag("--velocity-floor",velocity->value());
        flag("--tempo",tempo->value());flag("--transpose",transpose->value());flag("--bend-range",bend->value());
        const int q[]={0,4,8,16,32};flag("--quantize",q[grid->currentIndex()]);o.flags<<"--device"<<(device->currentIndex()==1?"cuda":device->currentIndex()==2?"auto":"cpu");
        runner.start(item->data(File).toString(),o);
    }
    void closeEvent(QCloseEvent* e) override {
        if(closePrompt){e->ignore();return;}
        if(running&&!closing){
            closePrompt=true;
            const auto reply=QMessageBox::question(this,QStringLiteral("停止转换？"),QStringLiteral("退出会停止队列并取消正在进行的转换。已完成的输出会保留。"));
            closePrompt=false;
            if(reply!=QMessageBox::Yes){
                if(!runner.active()&&running)QTimer::singleShot(0,this,[this]{if(running&&!runner.active())next();});
                e->ignore();return;
            }
        }
        closing=stopping=true;
        if(runner.active()){runner.cancel();e->ignore();return;}
        saveQueue();settings.sync();e->accept();
    }
    void dragEnterEvent(QDragEnterEvent* e)override{if(e->mimeData()->hasUrls())e->acceptProposedAction();}
    void dropEvent(QDropEvent* e)override{for(auto url:e->mimeData()->urls())if(url.isLocalFile())enqueue(url.toLocalFile());e->acceptProposedAction();}
};
}
int main(int argc,char**argv){
    QApplication app(argc,argv);
    app.setOrganizationName("VOCAL2MIDI");app.setApplicationName("VOCAL2MIDI Native");app.setApplicationVersion("3.2.0");
    auto args=app.arguments();
    if(args.size()==2 && args[1]=="--queue-smoke"){
        QTemporaryDir tmp;if(!tmp.isValid())return 2;
        QSettings::setDefaultFormat(QSettings::IniFormat);
        QSettings::setPath(QSettings::IniFormat,QSettings::UserScope,tmp.path());
        app.setOrganizationName("VOCAL2MIDI-queue-selftest");app.setApplicationName("native-queue");
        // Migrate old settings: preserve the explicit Demucs model, but a new
        // independent backend setting defaults to UMX-L.
        {QSettings old;old.setValue("demucs",tmp.filePath("legacy-demucs.onnx"));old.sync();}
        QStringList files;for(auto n:{"a.wav","b.wav"}){QFile f(tmp.filePath(n));if(!f.open(QIODevice::WriteOnly))return 2;files<<f.fileName();}
        {Window w;if(w.backend->currentIndex()!=0||w.demucs->text()!=tmp.filePath("legacy-demucs.onnx")||w.umxl->text()==w.demucs->text())return 7; for(const auto& f:files)w.enqueue(f);
            w.list->setCurrentRow(1);w.up->click();if(w.list->item(0)->data(Window::File).toString()!=files[1])return 3;
            w.backend->setCurrentIndex(1);w.transpose->setValue(4);w.ffmpeg->setText(tmp.filePath("absent.exe"));w.start->click();
            QEventLoop events;QTimer::singleShot(100,&events,&QEventLoop::quit);events.exec();
            if(w.running||w.list->item(0)->data(Window::State).toInt()!=3||w.list->item(1)->data(Window::State).toInt()!=3)return 4;
            w.retry->click();w.close();}
        {Window w;if(w.list->count()!=2||w.backend->currentIndex()!=1||w.transpose->value()!=4||w.list->item(0)->data(Window::File).toString()!=files[1]||w.list->item(0)->data(Window::State).toInt()!=0)return 5;
            w.list->setCurrentRow(0);w.clear->click();w.close();}
        {Window w;if(w.list->count()!=1)return 6;}
        return 0;
    }
    if(args.size()==2 && args[1]=="--ui-smoke"){app.setApplicationName("native-ui-smoke");Window w;w.show();QTimer::singleShot(150,&app,&QCoreApplication::quit);return app.exec();}
    // Noninteractive route through the exact same decoder, worker and publisher used by the UI.
    if(args.size()>=2 && args[1]=="--batch-check"){
        if(args.size()<8)return 2;
        Runner r;JobOptions o;o.engine=appFile("vocal2midi_native.exe");o.ffmpeg=args[2];o.swift=args[3];o.separationModel=args[4];
        o.mix=o.separationModel!="-";o.output=args[6];o.flags=args.mid(8);
        // Existing batch-check call semantics use Demucs unless explicitly switched.
        const int bi=o.flags.indexOf("--backend");
        o.umxl=(bi>=0&&bi+1<o.flags.size()&&o.flags[bi+1]=="umxl");
        r.done=[&](bool ok,const QString& msg){QTextStream(stderr)<<(ok?"result=ok":msg==QStringLiteral("已取消")?"result=cancelled":msg.startsWith(QStringLiteral("未检测到音符"))?"result=no-notes":"result=failure")<<" "<<msg<<Qt::endl;app.exit(ok?0:1);};
        QTimer::singleShot(0,&r,[&]{r.start(args[5],o);if(args[7]=="cancel")QTimer::singleShot(1,&r,[&]{r.cancel();});});
        return app.exec();
    }
    // QSettings sync is atomic but two GUIs would still overwrite the same queue
    // with different snapshots. Keep a single live interactive instance per user.
    const auto settingsDir=QStandardPaths::writableLocation(QStandardPaths::AppLocalDataLocation);
    if(settingsDir.isEmpty()||!QDir().mkpath(settingsDir)){
        QMessageBox::critical(nullptr,QStringLiteral("配置目录"),QStringLiteral("无法创建本地配置目录。"));return 1;
    }
    QLockFile instance(QDir(settingsDir).filePath("interactive.lock"));
    instance.setStaleLockTime(0);
    if(!instance.tryLock(0)){
        QMessageBox::warning(nullptr,QStringLiteral("VOCAL2MIDI"),QStringLiteral("已有原生窗口正在运行，或本地配置目录不可写。请先关闭另一个窗口。"));return 1;
    }
    Window w;for(const auto& input:args.mid(1))w.enqueue(input);w.show();return app.exec();
}
