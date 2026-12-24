#include "demucs.hpp"

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <iostream>
#include <stdexcept>

namespace {
constexpr std::size_t window = 343980;
constexpr std::size_t stride = 257985;

void require(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

bool close(float a, float b) {
    return std::abs(a - b) < 5e-7f;
}

std::vector<float> fixture(std::size_t n) {
    // Numeric in-memory test data; never written or played.
    std::vector<float> values(2 * n);
    for (std::size_t i = 0; i < n; ++i) {
        values[i] = static_cast<float>(i % 17) / 20 - 0.3f;
        values[n + i] = static_cast<float>(i % 29) / 35 - 0.7f;
    }
    return values;
}
}

int main() {
    try {
        for (const auto n : {std::size_t{0}, std::size_t{1}, std::size_t{2}, stride - 1, stride,
                             stride + 1, window, window + 1, 2 * stride + 101}) {
            const auto samples = fixture(n);
            for (const int shift : {-1, 0, 7841, 22050}) {
                std::size_t calls = 0;
                const auto result = v2m::separate(samples, [&](const auto& chunk) {
                    require(chunk.size() == 2 * window, "wrong model input size");
                    ++calls;
                    return chunk;
                }, shift);
                const auto shifted = n ? n + (shift < 0 ? 0 : 22050 - shift) : 0;
                require(calls == (shifted + stride - 1) / stride, "wrong window count");
                require(result.size() == samples.size(), "wrong merged size");
                require(std::equal(samples.begin(), samples.end(), result.begin(), close),
                        "identity callback did not round-trip");
            }
        }

        // Stereo references are {0, 1, 2}; the sample deviation is 1.
        const auto normalized_check = v2m::separate({0, 0, 2, 0, 2, 2}, [](const auto& chunk) {
            const auto trim = (window - 3) / 2;
            require(close(chunk[trim], -1) && close(chunk[trim + 2], 1), "wrong left normalization");
            require(close(chunk[window + trim + 1], 1), "wrong right normalization");
            require(chunk[trim - 1] == 0 && chunk[trim + 3] == 0, "wrong zero padding");
            return std::vector<float>(chunk.size(), 0.0f);
        }, -1);
        require(std::all_of(normalized_check.begin(), normalized_check.end(), [](float x) { return x == 1; }),
                "wrong mean restoration");

        const auto samples = fixture(window + 1);
        std::vector<float> first_chunk;
        const std::size_t trim = (window - (window + 1 - stride)) / 2;
        const auto merged = v2m::separate(samples, [&](const auto& chunk) {
            if (first_chunk.empty()) {
                first_chunk = chunk;
                return std::vector<float>(chunk.size(), 1);
            }
            require(chunk[trim - 1] == first_chunk[stride - 1], "left context not preserved");
            require(chunk[trim + 1] == first_chunk[stride + 1], "tail not centered");
            require(chunk[trim + window + 1 - stride] == 0, "right pad is not zero");
            return std::vector<float>(chunk.size(), -1);
        }, -1);
        const float mean = (merged[0] + merged[window]) / 2;
        const float scale = merged[0] - mean;
        const auto middle = stride + (window - stride) / 2;
        const float w1 = static_cast<float>(window - middle);
        const float w2 = static_cast<float>(middle - stride + 1);
        require(close(merged[middle], mean + scale * (w1 - w2) / (w1 + w2)), "wrong overlap weights");

        bool rejected = false;
        try {
            v2m::separate({0, 0}, [](const auto&) { return std::vector<float>{0}; }, -1);
        } catch (const std::runtime_error&) {
            rejected = true;
        }
        require(rejected, "expected malformed callback output to be rejected");
        std::cout << "36 identity cases and normalization, tail context, overlap and error checks passed\n";
        return 0;
    } catch (const std::exception& ex) {
        std::cerr << ex.what() << '\n';
        return 1;
    }
}
