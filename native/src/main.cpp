#include "v2m.hpp"
#include "demucs.hpp"
#include "umxl.hpp"
#include <algorithm>
#include <cmath>
#include <iostream>
#include <stdexcept>
#include <string>

namespace fs = std::filesystem;

// Reserve a new directory, never overwrite output belonging to an earlier run.
static void publish(const fs::path& dir, const std::vector<v2m::Note>& notes,
                    const std::vector<float>* vocals, const v2m::Options& opts) {
    if (!fs::create_directory(dir))
        throw std::runtime_error("Output directory already exists. Choose a new directory.");
    const auto mid = dir / "vocals.mid", csv = dir / "vocals_notes.csv";
    const auto wav = dir / "vocals.wav";
    try {
        if (vocals) v2m::write_stereo(wav, *vocals);
        v2m::write_midi(mid, notes, opts);
        v2m::write_csv(csv, notes);
        if (fs::file_size(mid) == 0 || fs::file_size(csv) == 0)
            throw std::runtime_error("Output file is empty");
    } catch (...) {
        std::error_code ec;
        if (vocals) fs::remove(wav, ec);
        fs::remove(mid, ec);
        fs::remove(csv, ec);
        fs::remove(dir, ec);
        throw;
    }
}

int wmain(int argc, wchar_t** argv) {
    const std::wstring mode = argc > 1 ? argv[1] : L"";
    const bool probe = mode == L"--probe";
    const bool providers = mode == L"--providers";
    const bool mix = mode == L"--mix" || mode == L"--umxl";
    if (providers) {
        if (argc != 2) { std::cerr << "Usage: vocal2midi_native --providers\n"; return 2; }
        try { std::cout << v2m::ort_provider_report() << '\n'; return 0; }
        catch (const std::exception& e) { std::cerr << "Provider query failed: " << e.what() << '\n'; return 1; }
    }
    const int positional=probe ? 3 : mix ? 6 : 4;
    if (argc < positional || (argc-positional)%2 || (probe && argc!=3)) {
        std::cerr << "Usage: vocal2midi_native MODEL.onnx VOCALS.wav NEW_OUTPUT_DIR\n"
                     "       vocal2midi_native --probe MODEL.onnx\n"
                     "       vocal2midi_native --providers\n"
                     "       vocal2midi_native --umxl UMXL.onnx SWIFT.onnx MIX.wav NEW_OUTPUT_DIR\n"
                     "       vocal2midi_native --mix DEMUCS.onnx SWIFT.onnx MIX.wav NEW_OUTPUT_DIR [--backend umxl|demucs]\n"
                     "         MIX.wav must be 44.1 kHz mono or stereo. Options: --fmin, --fmax, --confidence, --hold-ms, --min-ms, --velocity-floor, --transpose, --quantize (0/4/8/16/32), --tempo, --bend-range, --device cpu; --umxl-threads 1..16.\n";
        return 2;
    }
    try {
        v2m::Options opts;
        int threads=0;
        bool umxl=mode==L"--umxl";
        for (int i=positional;i<argc;i+=2) {
            const std::wstring k=argv[i], v=argv[i+1];
            if(k==L"--backend"){
                if(!mix||(v!=L"umxl"&&v!=L"demucs")||(mode==L"--umxl"&&v!=L"umxl"))
                    throw std::invalid_argument("Select --umxl or --mix with a valid explicit backend");
                umxl=v==L"umxl";continue;
            }
            if(k==L"--device") {
                if(v!=L"cpu") throw std::invalid_argument("This CPU-only build only supports --device cpu");
                continue;
            }
            size_t used=0; const double x=std::stod(v,&used);
            auto range=[&](double lo,double hi,bool integer=false){
                if(used!=v.size() || !std::isfinite(x) || x<lo || x>hi || (integer && std::floor(x)!=x))
                    throw std::invalid_argument("parameter outside supported range");
                return x;
            };
            if(k==L"--umxl-threads") threads=static_cast<int>(range(1,16,true));
            else if(k==L"--fmin") opts.fmin=static_cast<float>(range(46.875,2000));
            else if(k==L"--fmax") opts.fmax=static_cast<float>(range(50,2093.75));
            else if(k==L"--confidence") opts.confidence=range(0,1);
            else if(k==L"--hold-ms") opts.hold_seconds=range(0,120)/1000;
            else if(k==L"--min-ms") opts.min_seconds=range(1,1000)/1000;
            else if(k==L"--velocity-floor") opts.velocity_floor=range(0,.95);
            else if(k==L"--transpose") opts.transpose=static_cast<int>(range(-24,24,true));
            else if(k==L"--tempo") opts.bpm=static_cast<int>(range(40,240,true));
            else if(k==L"--bend-range") opts.bend_range=static_cast<int>(range(0,24,true));
            else if(k==L"--quantize") {
                opts.grid=static_cast<int>(range(0,32,true));
                if(opts.grid!=0 && opts.grid!=4 && opts.grid!=8 && opts.grid!=16 && opts.grid!=32)
                    throw std::invalid_argument("unsupported quantization");
            } else throw std::invalid_argument("unknown option");
        }
        if(threads&&!umxl)throw std::invalid_argument("--umxl-threads requires UMX-L separation");
        if(opts.fmax<opts.fmin*std::pow(2093.75/46.875,1./94))
            throw std::invalid_argument("Pitch bounds must span at least one SwiftF0 bin");
        const fs::path model(argv[probe ? 2 : mix ? 3 : 1]);
        std::vector<float> audio, separated;
        if (mix) {
            std::cerr<<"stage:read\n";
            auto input = umxl ? v2m::read_stereo(argv[4],v2m::umxl_max_frames()) : v2m::read_stereo(argv[4]);
            if (input.empty()) throw std::runtime_error("Mix WAV contains no samples");
            if(umxl){
                separated=v2m::separate_umxl(std::move(input),argv[2],threads);
                // Use precisely the PCM16 material that will be published, matching the validated
                // UMXL experimental route rather than silently switching to float transcription.
                v2m::quantize_stereo_pcm16(separated);
            }else{
            v2m::VocalModel separator(argv[2]);
            size_t windowIndex=0, total=1+(input.size()/2-1)/257985;
            // The experimental CLI uses a deterministic pass without Demucs's random shift.
            separated = v2m::separate(input, [&](const std::vector<float>& window) {
                std::cerr<<"stage:separate "<<++windowIndex<<"/"<<total<<"\n";
                return separator.run(window);
            }, -1);
            }
            audio = v2m::stereo_to_pitch(separated);
        } else {
            audio = probe ? std::vector<float>(16000, 0.f) : v2m::read_wav(argv[2]);
        }
        std::cerr<<"stage:transcribe\n";
        const auto frames = v2m::infer(model, audio, opts.fmin, opts.fmax);
        if (frames.size() != std::max<std::size_t>(1, audio.size() / 256))
            throw std::runtime_error("Unexpected SwiftF0 frame count");
        auto notes = v2m::segment(frames,opts);
        v2m::postprocess(notes,frames,opts);
        std::cout << "samples=" << audio.size() << " frames=" << frames.size()
                  << " notes=" << notes.size() << '\n';
        if (probe) {
            for (const auto& f : frames)
                if (f.confidence != 0 || !std::isfinite(f.loudness))
                    throw std::runtime_error("Silence validation failed");
            return notes.empty() ? 0 : 1;
        }
        if (notes.empty()) {
            std::cerr << "No notes detected. Check the isolated vocal track. No files written.\n";
            return 3;
        }
        std::cerr<<"stage:export\n";
        publish(argv[mix ? 5 : 3], notes, mix ? &separated : nullptr,opts);
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "Conversion failed: " << e.what() << '\n';
        return 1;
    }
}
