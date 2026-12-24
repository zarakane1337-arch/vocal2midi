#include "v2m.hpp"
#include "demucs.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <fstream>
#include <limits>
#include <stdexcept>

namespace v2m {
namespace {
constexpr std::uint32_t target_rate = 16000;
constexpr std::uint32_t stereo_rate = 44100;

[[noreturn]] void bad_wav(const char* reason) {
    throw std::runtime_error(std::string("WAV: ") + reason);
}

void read_exact(std::ifstream& in, std::uint8_t* p, std::size_t n) {
    if (!in.read(reinterpret_cast<char*>(p), static_cast<std::streamsize>(n)))
        bad_wav("truncated file or read error");
}

std::uint32_t little(const std::uint8_t* p, unsigned n) {
    std::uint32_t value = 0;
    for (unsigned i = 0; i < n; ++i)
        value |= std::uint32_t(p[i]) << (i * 8);
    return value;
}

void put_little(std::uint8_t* p, std::uint32_t value, unsigned n) {
    for (unsigned i = 0; i < n; ++i)
        p[i] = static_cast<std::uint8_t>(value >> (i * 8));
}

// Integrate the piecewise-constant input over each output interval when
// downsampling: a box low-pass filter, rather than unfiltered decimation.
std::vector<float> resample(std::vector<float> input, std::uint32_t rate) {
    if (rate == target_rate || input.empty()) return input;
    const auto count = (std::uint64_t(input.size()) * target_rate + rate / 2) / rate;
    if (count > input.max_size()) bad_wav("resampled audio exceeds address space");
    std::vector<float> out(static_cast<std::size_t>(count));
    const double step = double(rate) / target_rate;
    if (rate > target_rate) {
        for (std::size_t i = 0; i < out.size(); ++i) {
            const double begin = i * step;
            const double end = std::min((i + 1) * step, double(input.size()));
            double sum = 0.0;
            for (auto j = static_cast<std::size_t>(begin); j < input.size() && double(j) < end; ++j) {
                const double width = std::min(end, double(j + 1)) - std::max(begin, double(j));
                sum += input[j] * width;
            }
            out[i] = static_cast<float>(sum / (end - begin));
        }
    } else {
        for (std::size_t i = 0; i < out.size(); ++i) {
            const double pos = std::clamp((i + 0.5) * step - 0.5, 0.0, double(input.size() - 1));
            const auto j = static_cast<std::size_t>(pos);
            const double frac = pos - j;
            out[i] = static_cast<float>((1.0 - frac) * input[j] + frac * input[std::min(j + 1, input.size() - 1)]);
        }
    }
    return out;
}
std::vector<float> read_samples(const std::filesystem::path& path, bool stereo, std::size_t max_frames=std::numeric_limits<std::size_t>::max()) {
    std::ifstream in(path, std::ios::binary | std::ios::ate);
    if (!in) bad_wav("could not open input");
    const auto file_size = in.tellg();
    if (file_size < 12) bad_wav("missing RIFF header");
    in.seekg(0);
    std::array<std::uint8_t, 40> header{};
    read_exact(in, header.data(), 12);
    if (std::memcmp(header.data(), "RIFF", 4) || std::memcmp(header.data() + 8, "WAVE", 4))
        bad_wav("expected little-endian RIFF/WAVE");
    const std::uint64_t end = 8 + std::uint64_t(little(header.data() + 4, 4));
    if (end < 12 || end > static_cast<std::uint64_t>(file_size))
        bad_wav("invalid or truncated RIFF size");

    std::uint64_t data_pos = 0;
    std::uint32_t data_size = 0, rate = 0, channels = 0, align = 0, bits = 0, format = 0;
    bool have_format = false;
    for (std::uint64_t pos = 12; pos < end;) {
        if (end - pos < 8) bad_wav("truncated chunk header");
        in.seekg(static_cast<std::streamoff>(pos));
        read_exact(in, header.data(), 8);
        const auto size = little(header.data() + 4, 4);
        pos += 8;
        const std::uint64_t next = pos + std::uint64_t(size) + (size & 1u);
        if (next > end) bad_wav("truncated chunk data or padding");
        if (std::memcmp(header.data(), "fmt ", 4) == 0) {
            if (have_format || size < 16 || size == 17) bad_wav("invalid fmt chunk");
            read_exact(in, header.data(), std::min<std::size_t>(header.size(), size));
            format = little(header.data(), 2);
            channels = little(header.data() + 2, 2);
            rate = little(header.data() + 4, 4);
            const auto byte_rate = little(header.data() + 8, 4);
            align = little(header.data() + 12, 2);
            bits = little(header.data() + 14, 2);
            const auto extension = size >= 18 ? little(header.data() + 16, 2) : 0u;
            if (size >= 18 && extension > size - 18) bad_wav("truncated fmt extension");
            if (format == 0xfffeu) {
                constexpr std::uint8_t subtype_tail[] = {
                    0, 0, 0, 0, 0x10, 0, 0x80, 0, 0, 0xaa, 0, 0x38, 0x9b, 0x71
                };
                if (size < 40 || extension < 22 ||
                    std::memcmp(header.data() + 26, subtype_tail, sizeof subtype_tail))
                    bad_wav("unsupported extensible subtype");
                const auto valid_bits = little(header.data() + 18, 2);
                if (!valid_bits || valid_bits > bits) bad_wav("invalid valid-bit count");
                format = little(header.data() + 24, 2);
                if (format == 3 && valid_bits != bits) bad_wav("invalid float valid-bit count");
            }
            if (!((format == 1 && (bits == 16 || bits == 24 || bits == 32)) ||
                  (format == 3 && bits == 32))) bad_wav("expected PCM16/24/32 or IEEE float32");
            if (!rate || !channels || align != channels * (bits / 8) ||
                byte_rate != std::uint64_t(rate) * align)
                bad_wav("inconsistent sample rate, channel count or frame size");
            have_format = true;
        } else if (std::memcmp(header.data(), "data", 4) == 0) {
            if (data_pos) bad_wav("multiple data chunks are unsupported");
            data_pos = pos;
            data_size = size;
        }
        pos = next;
    }
    if (!have_format || !data_pos) bad_wav("missing fmt or data chunk");
    if (data_size % align) bad_wav("partial frame in data chunk");
    if (stereo && (rate != stereo_rate || channels > 2))
        bad_wav("separation requires a 44.1 kHz mono or stereo input");

    const auto width = bits / 8;
    const std::size_t frames = data_size / align;
    if(frames>max_frames)
        bad_wav("UMX-L full-track input exceeds 10-minute or available-memory limit; split the recording or close other apps");
    std::vector<float> samples;
    if (frames > samples.max_size() / (stereo ? 2 : 1))
        bad_wav("decoded audio exceeds address space");
    samples.resize(frames * (stereo ? 2 : 1));
    const std::size_t buffer_frames = std::max(1u, 65536u / align);
    std::vector<std::uint8_t> buffer(buffer_frames * align);
    in.seekg(static_cast<std::streamoff>(data_pos));
    for (std::size_t i = 0; i < frames;) {
        const auto batch = std::min(buffer_frames, frames - i);
        read_exact(in, buffer.data(), batch * align);
        for (std::size_t j = 0; j < batch; ++j) {
            double sum = 0.0;
            for (std::uint32_t c = 0; c < channels; ++c) {
                const auto value = little(buffer.data() + j * align + c * width, width);
                double decoded;
                if (format == 3) {
                    static_assert(sizeof(float) == 4 && std::numeric_limits<float>::is_iec559,
                                  "WAV float requires IEEE-754 binary32");
                    float sample;
                    std::memcpy(&sample, &value, 4);
                    if (!std::isfinite(sample)) bad_wav("non-finite float sample");
                    decoded = sample;
                } else {
                    const auto half = std::int64_t(1) << (bits - 1);
                    const auto signed_value = std::int64_t(value) - (value >= half ? 2 * half : 0);
                    decoded = double(signed_value) / double(half);
                }
                if (stereo)
                    samples[c * frames + i + j] = static_cast<float>(decoded);
                else
                    sum += decoded;
            }
            if (!stereo)
                samples[i + j] = static_cast<float>(sum / channels);
            else if (channels == 1)
                samples[frames + i + j] = samples[i + j];
        }
        i += batch;
    }
    if (stereo) return samples;
    return resample(std::move(samples), rate);
}
} // namespace

std::vector<float> read_wav(const std::filesystem::path& path) {
    return read_samples(path, false);
}

std::vector<float> read_stereo(const std::filesystem::path& path, std::size_t max_frames) {
    return read_samples(path, true, max_frames);
}

std::vector<float> stereo_to_pitch(const std::vector<float>& stereo) {
    if (stereo.size() % 2) bad_wav("expected equally sized planar channels");
    const auto frames = stereo.size() / 2;
    std::vector<float> mono(frames);
    for (std::size_t i = 0; i < frames; ++i) {
        mono[i] = static_cast<float>((static_cast<double>(stereo[i]) + stereo[frames + i]) * 0.5);
    }
    return resample(std::move(mono), stereo_rate);
}

namespace {
int quantize_pcm16(float sample) {
    if(!std::isfinite(sample))bad_wav("non-finite stereo output sample");
    const auto bounded=std::clamp(sample,-1.0f,1.0f);
    // Same signed high word used by write_stereo and the libsndfile reference.
    const auto high_word=std::floor((double(bounded)*0x1p31+0.5)/0x1p16);
    return std::min(32767,static_cast<int>(high_word));
}
}
void quantize_stereo_pcm16(std::vector<float>& stereo){
    for(auto& f:stereo)f=float(quantize_pcm16(f))/32768.f;
}
void write_stereo(const std::filesystem::path& path, const std::vector<float>& stereo) {
    constexpr unsigned align = 4;
    constexpr unsigned header_size = 44;
    const auto frames = stereo.size() / 2;
    if (stereo.size() % 2) bad_wav("stereo output requires equally sized planar channels");
    if (frames > (std::numeric_limits<std::uint32_t>::max() - 36) / align)
        bad_wav("stereo output exceeds RIFF size limit");
    for (const auto sample : stereo)
        if (!std::isfinite(sample)) bad_wav("non-finite stereo output sample");
    const auto bytes = static_cast<std::uint32_t>(frames * align);
    std::array<std::uint8_t, header_size> header{};
    std::memcpy(header.data(), "RIFF", 4);
    put_little(header.data() + 4, 36 + bytes, 4);
    std::memcpy(header.data() + 8, "WAVEfmt ", 8);
    put_little(header.data() + 16, 16, 4);
    put_little(header.data() + 20, 1, 2);
    put_little(header.data() + 22, 2, 2);
    put_little(header.data() + 24, stereo_rate, 4);
    put_little(header.data() + 28, stereo_rate * align, 4);
    put_little(header.data() + 32, align, 2);
    put_little(header.data() + 34, 16, 2);
    std::memcpy(header.data() + 36, "data", 4);
    put_little(header.data() + 40, bytes, 4);

    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    if (!out) bad_wav("could not open stereo output");
    const auto write_exact = [&out](const std::uint8_t* data, std::size_t size) {
        if (!out.write(reinterpret_cast<const char*>(data), static_cast<std::streamsize>(size)))
            bad_wav("could not write stereo output");
    };
    write_exact(header.data(), header.size());
    std::array<std::uint8_t, 16384> buffer{};
    for (std::size_t i = 0; i < frames;) {
        const auto count = std::min(buffer.size() / align, frames - i);
        for (std::size_t j = 0; j < count; ++j) {
            put_little(buffer.data() + j * align, static_cast<std::uint16_t>(quantize_pcm16(stereo[i + j])), 2);
            put_little(buffer.data() + j * align + 2, static_cast<std::uint16_t>(quantize_pcm16(stereo[frames + i + j])), 2);
        }
        write_exact(buffer.data(), count * align);
        i += count;
    }
    out.close();
    if (!out) bad_wav("could not close stereo output");
}
} // namespace v2m
