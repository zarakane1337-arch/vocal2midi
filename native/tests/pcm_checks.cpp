#include "demucs.hpp"

#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <iterator>
#include <limits>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
std::vector<unsigned char> read_bytes(const std::filesystem::path& path) {
    std::ifstream in(path, std::ios::binary);
    if (!in) throw std::runtime_error("cannot open PCM test output");
    return {std::istreambuf_iterator<char>(in), std::istreambuf_iterator<char>()};
}

void check(const std::filesystem::path& path) {
    const auto inf = std::numeric_limits<float>::infinity();
    // First half is the left channel; second half is the right channel.
    const std::vector<float> samples = {
        -2.0f, -1.0f, -0x1p-31f, -0x1p-32f, -0x1p-16f, 0x1.fffffep-16f,
        2.0f,  1.0f,   0x1p-31f,  0x1p-32f,  0x1p-16f, -0x1.000002p-15f,
    };
    const std::vector<std::int16_t> expected = {
        -32768, 32767, -32768, 32767, -1, 0, 0, 0, -1, 0, 1, -1,
    };
    v2m::write_stereo(path, samples);
    const auto bytes = read_bytes(path);
    if (bytes.size() != 44 + 2 * expected.size())
        throw std::runtime_error("unexpected PCM test WAV size");
    for (std::size_t i = 0; i < expected.size(); ++i) {
        const auto raw = unsigned(bytes[44 + 2 * i]) | (unsigned(bytes[45 + 2 * i]) << 8);
        const auto actual = raw < 32768 ? int(raw) : int(raw) - 65536;
        if (actual != expected[i])
            throw std::runtime_error("PCM16 interleaved sample " + std::to_string(i) +
                ": expected " + std::to_string(expected[i]) + ", got " + std::to_string(actual));
    }
    for (const auto nonfinite : {inf, -inf, std::numeric_limits<float>::quiet_NaN()}) {
        bool rejected = false;
        try {
            v2m::write_stereo(path, {0.0f, nonfinite});
        } catch (const std::runtime_error& e) {
            rejected = std::string(e.what()) == "WAV: non-finite stereo output sample";
        }
        if (!rejected || read_bytes(path) != bytes)
            throw std::runtime_error("non-finite input must be rejected before writing output");
    }
    std::filesystem::remove(path);
    std::cout << "12 PCM16 boundary samples and 3 non-finite rejections passed\n";
}

void write_vector(const std::filesystem::path& input, const std::filesystem::path& output) {
    static_assert(sizeof(float) == 4 && std::numeric_limits<float>::is_iec559,
                  "PCM test vector requires binary32");
    std::ifstream in(input, std::ios::binary | std::ios::ate);
    const auto size = in.tellg();
    if (size < 0 || size % (2 * sizeof(float)))
        throw std::runtime_error("bad planar float32 PCM test vector size");
    std::vector<float> samples(static_cast<std::size_t>(size) / sizeof(float));
    in.seekg(0);
    if (!in.read(reinterpret_cast<char*>(samples.data()), static_cast<std::streamsize>(size)))
        throw std::runtime_error("cannot read PCM test vector");
    v2m::write_stereo(output, samples);
}
} // namespace

int main(int argc, char** argv) {
    try {
        if (argc == 2) check(argv[1]);
        else if (argc == 3) write_vector(argv[1], argv[2]);
        else throw std::runtime_error("usage: pcm_checks [planar-f32-input] output.wav");
    } catch (const std::exception& e) {
        std::cerr << e.what() << '\n';
        return 1;
    }
}
