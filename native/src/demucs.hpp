#pragma once
#include <filesystem>
#include <limits>
#include <functional>
#include <memory>
#include <vector>

namespace v2m {
// Channel-major (planar) stereo at 44100 Hz, fixed model windows of 343980 samples.
std::vector<float> read_stereo(const std::filesystem::path& path, std::size_t max_frames=std::numeric_limits<std::size_t>::max());
void quantize_stereo_pcm16(std::vector<float>& stereo);
void write_stereo(const std::filesystem::path& path, const std::vector<float>& stereo);
// Average the channel-major 44.1 kHz stereo signal and resample to 16 kHz mono.
std::vector<float> stereo_to_pitch(const std::vector<float>& stereo);
std::vector<float> spectrum(const std::vector<float>& wave);
std::vector<float> inverse_spectrum(const std::vector<float>& spec);
class VocalModel {
    struct Impl;
    std::unique_ptr<Impl> impl;
public:
    explicit VocalModel(const std::filesystem::path& model, int device = 0);
    ~VocalModel();
    std::vector<float> run(const std::vector<float>& wave);
};
std::vector<float> separate(const std::vector<float>& stereo,
    const std::function<std::vector<float>(const std::vector<float>&)>& run, int shift);
}
