#include "runner.hpp"
#include <QDir>
#include <QFileInfo>
#include <QTimer>
#include <utility>
Runner::Runner(QObject *parent):QObject(parent) {
    process.setProcessChannelMode(QProcess::MergedChannels);
    connect(&process,&QProcess::readyReadStandardOutput,this,[this]{
        const auto bytes=process.readAllStandardOutput();
        log=(log+QString::fromUtf8(bytes)).right(2500);
        pending+=bytes;
        while(pending.contains('\n')){
            const auto pos=pending.indexOf('\n');
            const auto line=pending.left(pos).trimmed();pending.remove(0,pos+1);
            if(line.startsWith("stage:") && status)status(QString::fromUtf8(line.mid(6)));
        }
        if(pending.size()>4096)pending=pending.right(4096);
    });
    connect(&process,&QProcess::started,this,[this]{if(cancelled)process.kill();});
    connect(&process,&QProcess::finished,this,&Runner::onFinish);
    connect(&process,&QProcess::errorOccurred,this,[this](QProcess::ProcessError err){
        if(err==QProcess::FailedToStart && phase!=Idle)
            finish(false,cancelled?QStringLiteral("已取消"):QStringLiteral("无法启动程序：")+process.errorString());
    });
}
Runner::~Runner(){
    disconnect(&process,nullptr,this,nullptr);
    if(process.state()!=QProcess::NotRunning){process.kill();process.waitForFinished(-1);}
}
void Runner::launch(const QString& exe,const QStringList& args){
    log.clear();pending.clear();process.setWorkingDirectory(work->path());
    process.setProgram(exe);process.setArguments(args);process.start();
}
void Runner::start(const QString& source,const JobOptions& opts){
    if(active())return;
    options=opts; input=QFileInfo(source).absoluteFilePath(); cancelled=false;
    auto error=[this](const QString& msg){if(done)done(false,msg);};
    if(!QFileInfo(input).isFile())return error(QStringLiteral("输入文件不存在"));
    if(!QFileInfo(options.ffmpeg).isFile())
        return error(QStringLiteral("缺少 FFmpeg 音频解码器。请在模型与参数中选择可信本地 ffmpeg.exe；程序不会自动下载。"));
    for(const auto& p:{options.engine,options.swift})
        if(!QFileInfo(p).isFile())return error(QStringLiteral("缺少文件：")+p);
    if(options.mix&&!QFileInfo(options.separationModel).isFile())
        return error((options.umxl?QStringLiteral("缺少 UMX-L 模型："):QStringLiteral("缺少 Demucs 模型："))+options.separationModel);
    if(options.output.isEmpty()||!QDir().mkpath(options.output))
        return error(QStringLiteral("无法创建输出目录"));
    // QProcess runs in the per-job directory; freeze user-relative paths first.
    options.engine=QFileInfo(options.engine).absoluteFilePath();
    options.ffmpeg=QFileInfo(options.ffmpeg).absoluteFilePath();
    options.swift=QFileInfo(options.swift).absoluteFilePath();
    if(options.mix)options.separationModel=QFileInfo(options.separationModel).absoluteFilePath();
    QDir parent(QFileInfo(options.output).absoluteFilePath());
    work=std::make_unique<QTemporaryDir>(parent.filePath(".v2m-job-XXXXXX"));
    if(!work->isValid())return finish(false,QStringLiteral("输出目录不可写"));
    QString stem=QFileInfo(source).completeBaseName()+"-vocal2midi";
    dest=parent.filePath(stem);

    wav=work->filePath("input.wav");result=work->filePath("result");
    phase=Decode;
    if(status)status(QStringLiteral("解码"));
    // Restrict both protocols and demuxers: e.g. a text playlist named .mp3
    // must not redirect FFmpeg to arbitrary files. Fail on decode errors rather than
    // publishing a silently truncated transcription.
    launch(options.ffmpeg,{"-nostdin","-hide_banner","-loglevel","error","-xerror","-protocol_whitelist","file",
          "-format_whitelist","wav,mp3,flac,aac,ogg,asf,mov,matroska,webm",
          "-i",input,"-map","0:a:0","-vn","-sn","-dn","-ar","44100","-ac","2","-c:a","pcm_s16le",wav});
}
void Runner::onFinish(int code,QProcess::ExitStatus how){
    if(phase==Idle)return;
    log=(log+QString::fromUtf8(process.readAllStandardOutput())).right(2500);
    if(cancelled)return finish(false,QStringLiteral("已取消"));
    if(code!=0||how!=QProcess::NormalExit)
        return finish(false,phase==Convert && code==3?QStringLiteral("未检测到音符；没有发布输出文件。"):
                      QStringLiteral("执行失败 (%1)：%2").arg(code).arg(log.trimmed()));
    if(phase==Decode){
        phase=Convert;QStringList args;
        if(options.mix)args<<(options.umxl?"--umxl":"--mix")<<options.separationModel;
        args<<options.swift<<wav<<result;args+=options.flags;
        if(status)status(QStringLiteral("转换"));
        launch(options.engine,args);return;
    }
    const QDir out(result);
    const auto complete=[&](const QString& name){QFileInfo f(out.filePath(name));return f.isFile()&&!f.isSymLink()&&f.size()>0;};
    if(!complete("vocals.mid")||!complete("vocals_notes.csv")||
        (options.mix&&!complete("vocals.wav")))
        return finish(false,QStringLiteral("缺少预期输出，未发布"));
    // Resolve numbering at publication, not before a potentially long conversion.
    // On Windows a rename does not replace an existing directory. If a competing
    // job claims the same name after our check, retry with another name.
    const auto stem=dest;
    bool published=false;
    for(int i=1;i<=100000;++i){
        dest=i==1?stem:stem+"-"+QString::number(i);
        if(QFileInfo::exists(dest)||QFileInfo(dest).isSymLink())continue;
        if(QDir().rename(result,dest)){published=true;break;}
        if(!QFileInfo::exists(dest)&&!QFileInfo(dest).isSymLink())break;
    }
    if(!published)return finish(false,QStringLiteral("无法发布输出目录"));
    finish(true,dest);
}
void Runner::finish(bool ok,const QString& msg){
    phase=Idle;work.reset();
    if(done)done(ok,msg);
}
void Runner::cancel(){
    if(!active())return;
    cancelled=true;
    if(process.state()!=QProcess::NotRunning)process.kill();
}
