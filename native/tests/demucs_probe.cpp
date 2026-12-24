#include "demucs.hpp"

#include <fstream>
#include <iostream>
#include <limits>
#include <stdexcept>

namespace fs = std::filesystem;

// Raw little-endian IEEE binary32 tensors for tools/check_demucs.py on Windows x64.
static_assert(sizeof(float) == 4 && std::numeric_limits<float>::is_iec559);
constexpr std::size_t wave_count = 2 * 343980;

static std::vector<float> read_input(const fs::path& path) {
    std::vector<float> data(wave_count);
    constexpr auto bytes = static_cast<std::streamsize>(wave_count * sizeof(float));
    std::ifstream input(path, std::ios::binary);
    if (!input.read(reinterpret_cast<char*>(data.data()), bytes) ||
        input.peek() != std::char_traits<char>::eof() || input.bad())
        throw std::runtime_error("Expected exactly 2 x 343980 float32 samples in input.bin");
    return data;
}

static void write_tensor(const fs::path& path, const std::vector<float>& data) {
    std::ofstream file(path, std::ios::binary | std::ios::trunc);
    const auto bytes = static_cast<std::streamsize>(data.size() * sizeof(float));
    file.write(reinterpret_cast<const char*>(data.data()), bytes);
    file.close();
    if (!file) throw std::runtime_error("Could not write probe tensor");
}

int wmain(int argc, wchar_t** argv) {
    if (argc != 3) {
        std::cerr << "Usage: demucs_probe VOCALS.onnx TEMP_DIR\n";
        return 2;
    }
    try {
        const fs::path root(argv[2]);
        const auto wave = read_input(root / "input.bin");
        const auto spec = v2m::spectrum(wave);
        const auto inverse = v2m::inverse_spectrum(spec);
        v2m::VocalModel model(argv[1]);
        const auto out = model.run(wave);
        write_tensor(root / "spec.bin", spec);
        write_tensor(root / "inverse.bin", inverse);
        write_tensor(root / "out.bin", out);
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "Demucs probe failed: " << e.what() << '\n';
        return 1;
    }
}
