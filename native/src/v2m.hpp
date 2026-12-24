#pragma once
#include <filesystem>
#include <vector>

namespace v2m {
struct Frame { double hz, confidence, loudness; };
struct Bend { double offset; int value; };
struct Note { double start, end; int pitch; double amplitude; std::vector<Bend> bends{}; };
struct Options {
    double min_seconds = .050, confidence = .3, hold_seconds = .030, velocity_floor = 0;
    float fmin = 70.f, fmax = 900.f;
    int transpose = 0, grid = 0, bpm = 120, bend_range = 0;
};
void postprocess(std::vector<Note>&, const std::vector<Frame>&, const Options&);

std::vector<float> read_wav(const std::filesystem::path& path);
std::vector<Frame> infer(const std::filesystem::path& model,
                         const std::vector<float>& audio, float fmin, float fmax, int device = 0);
std::vector<Note> segment(const std::vector<Frame>& frames, const Options& opts = {});
void write_midi(const std::filesystem::path& file, const std::vector<Note>& notes, const Options& opts = {});
void write_csv(const std::filesystem::path& file, const std::vector<Note>& notes);
}
