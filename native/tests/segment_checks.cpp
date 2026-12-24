#include "v2m.hpp"
#include <cmath>
#include <iostream>

// Numeric frame fixtures only; no audio synthesis or MIDI output.
int main() {
    if (!v2m::segment({}).empty()) return 1;
    if (!v2m::segment(std::vector<v2m::Frame>(32, {220, 0, -140})).empty()) return 2;
    std::vector<v2m::Frame> frames(16, {220, 0.99, -15});
    auto result = v2m::segment(frames);
    if (result.size() != 1) {
        std::cerr << "Expected one contiguous segment, got " << result.size();
        return 3;
    }
    const auto& note = result.front();
    if (note.pitch != 57 || std::abs(note.end - note.start - 0.256) > 1e-6 ||
        !(note.amplitude > 0 && note.amplitude <= 1)) return 4;
    frames.resize(2);
    if (!v2m::segment(frames).empty()) return 5;
    return 0;
}
