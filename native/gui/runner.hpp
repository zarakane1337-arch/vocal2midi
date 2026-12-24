#pragma once
#include <QProcess>
#include <QTemporaryDir>
#include <QStringList>
#include <functional>
#include <memory>

// Only this QObject owns a child process; decoders and the CLI never overlap.
// Each conversion publishes one new directory after a clean process exit.
struct JobOptions {
    QString engine, ffmpeg, swift, separationModel, output;
    bool mix=true;
    bool umxl=true;
    QStringList flags;
};
class Runner : public QObject {
public:
    explicit Runner(QObject *parent=nullptr);
    ~Runner() override;
    bool active() const { return bool(work); }
    void start(const QString& input,const JobOptions& options);
    void cancel();
    std::function<void(const QString&)> status;
    std::function<void(bool,const QString&)> done;
private:
    QProcess process;
    std::unique_ptr<QTemporaryDir> work;
    JobOptions options;
    QString input, dest, wav, result, log;
    QByteArray pending;
    enum Phase { Idle,Decode,Convert } phase=Idle;
    bool cancelled=false;
    void launch(const QString&,const QStringList&);
    void onFinish(int,QProcess::ExitStatus);
    void finish(bool,const QString&);
};
