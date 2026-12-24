// Integration harness for the same controls, signal connections and Window::next used in the shipped GUI.
// The implementation is included here (anonymous-namespace Window), not linked from a second GUI.
#define main unused_application_entry_for_widget_test
#include "../gui/main.cpp"
#undef main
int main(int argc,char** argv) {
    QApplication app(argc,argv);
    app.setQuitOnLastWindowClosed(false);
    const auto a=app.arguments();
    if(a.size()!=7&&a.size()!=8)return 2; // ffmpeg, swift, demucs|- , existing input, empty output dir, expectation
    QTemporaryDir cfg;
    if(!cfg.isValid())return 2;
    QSettings::setDefaultFormat(QSettings::IniFormat);
    QSettings::setPath(QSettings::IniFormat,QSettings::UserScope,cfg.path());
    app.setOrganizationName("VOCAL2MIDI-window-test"); app.setApplicationName("window-acceptance");
    Window window;
    window.ffmpeg->setText(a[1]);window.swift->setText(a[2]);if(a.size()==8&&a[7]=="umxl"){window.backend->setCurrentIndex(0);window.umxl->setText(a[3]);}
    else {window.backend->setCurrentIndex(1);window.demucs->setText(a[3]);}
    window.mode->setCurrentIndex(a[3]=="-"?1:0);window.out->setText(a[5]);
    window.enqueue(a[4]);window.show();window.start->click();
    QTimer watch;
    QObject::connect(&watch,&QTimer::timeout,&app,[&]{
        auto x=window.list->item(0);
        if(!x)return app.exit(3);
        if(a[6]=="close"){
            if(window.closing && !window.runner.active() && !window.isVisible())
                app.exit(QDir(a[5]).isEmpty()?0:4);
        }else if(!window.running){
            const int s=x->data(Window::State).toInt();
            const auto d=x->data(Window::Detail).toString();
            const bool good=a[6]=="success" ? s==2&&QFileInfo(QDir(d).filePath("vocals.mid")).isFile()
                     : s==3&&d.startsWith(QStringLiteral("未检测到音符"))&&QDir(a[5]).isEmpty();
            if(!good)QTextStream(stderr)<<"state="<<s<<" "<<d<<Qt::endl;
            app.exit(good?0:5);
        }
    });
    if(a[6]=="close"){
        // Resolve the real QMessageBox in its nested event loop, then verify no temporary or published files remain.
        QTimer::singleShot(0,&window,[&]{
            QTimer::singleShot(0,&window,[]{if(auto q=qobject_cast<QMessageBox*>(QApplication::activeModalWidget()))q->button(QMessageBox::Yes)->click();});
            window.close();
        });
    }
    watch.start(5);
    QTimer::singleShot(300000,&app,[&]{app.exit(6);});return app.exec();
}
