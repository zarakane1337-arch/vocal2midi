#include "demucs.hpp"

#include <cstdint>
#include <fstream>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>

namespace fs = std::filesystem;

// Raw little-endian IEEE binary32, channel-major stereo on Windows x64.
static_assert(sizeof(float) == 4 && std::numeric_limits<float>::is_iec559);

static std::vector<float> read_tensor(const fs::path& path) {
    const auto size = fs::file_size(path);
    if (size == 0 || size % (2 * sizeof(float)) != 0 ||
        size > static_cast<std::uintmax_t>(std::numeric_limits<std::streamsize>::max())) {
        throw std::runtime_error("Expected nonempty planar stereo float32 input");
    }
    std::vector<float> data(static_cast<std::size_t>(size / sizeof(float)));
    std::ifstream file(path, std::ios::binary);
    if (!file.read(reinterpret_cast<char*>(data.data()), static_cast<std::streamsize>(size)) ||
        file.peek() != std::char_traits<char>::eof() || file.bad()) {
        throw std::runtime_error("Could not read the whole input tensor");
    }
    return data;
}

static void write_tensor(const fs::path& path, const std::vector<float>& data) {
    std::ofstream file(path, std::ios::binary | std::ios::trunc);
    file.write(reinterpret_cast<const char*>(data.data()),
               static_cast<std::streamsize>(data.size() * sizeof(float)));
    file.close();
    if (!file) throw std::runtime_error("Could not write the whole output tensor");
}

int wmain(int argc, wchar_t** argv) {
    if (argc < 5 || (argc - 2) % 3 != 0) {
        std::cerr << "Usage: whole_probe VOCALS.onnx (INPUT.f32 OUTPUT.f32 SHIFT)...\n"
                  << "SHIFT: -1 for no shift; 0..22050 for one explicit Demucs offset\n";
        return 2;
    }
    try {
        v2m::VocalModel model(argv[1]);
        for (int i = 2; i < argc; i += 3) {
            const std::wstring shift_arg(argv[i + 2]);
            std::size_t parsed = 0;
            const int shift = std::stoi(shift_arg, &parsed);
            if (parsed != shift_arg.size()) throw std::invalid_argument("Malformed shift");
            const auto wave = read_tensor(argv[i]);
            std::size_t windows = 0;
            const auto out = v2m::separate(wave, [&](const std::vector<float>& window) {
                ++windows;
                return model.run(window);
            }, shift);
            if (out.size() != wave.size()) throw std::runtime_error("Separation changed sample count");
            write_tensor(argv[i + 1], out);
            std::cout << "case=" << (i - 2) / 3 << " rate=44100 channels=2 samples=" << out.size() / 2
                      << " shift=" << shift << " windows=" << windows << std::endl;
        }
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "Demucs whole probe failed: " << e.what() << '\n';
        return 1;
    }
}
