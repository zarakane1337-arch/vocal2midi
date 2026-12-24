// Normalization and overlap-add behavior adapted from Demucs (api.py/apply.py).
// MIT License
//
// Copyright (c) Meta Platforms, Inc. and affiliates.
//
// Permission is hereby granted, free of charge, to any person obtaining a copy
// of this software and associated documentation files (the "Software"), to deal
// in the Software without restriction, including without limitation the rights
// to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
// copies of the Software, and to permit persons to whom the Software is
// furnished to do so, subject to the following conditions:
//
// The above copyright notice and this permission notice shall be included in all
// copies or substantial portions of the Software.
//
// THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
// IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
// FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
// AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
// LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
// OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
// SOFTWARE.

#include "demucs.hpp"

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <stdexcept>

namespace v2m {
namespace {
constexpr std::ptrdiff_t window = 343980;
constexpr std::ptrdiff_t stride = 257985;  // 25% overlap.
constexpr int max_shift = 22050;
}

std::vector<float> separate(const std::vector<float>& stereo,
    const std::function<std::vector<float>(const std::vector<float>&)>& run, int shift) {
    if (stereo.size() % 2 != 0) throw std::invalid_argument("expected planar stereo");
    if (shift < -1 || shift > max_shift) throw std::invalid_argument("shift must be -1 or 0..22050");
    if (!run) throw std::invalid_argument("missing separation callback");
    if (stereo.empty()) return {};

    const auto length = static_cast<std::ptrdiff_t>(stereo.size() / 2);
    const auto reference = [&](std::ptrdiff_t i) {
        return (static_cast<double>(stereo[i]) + stereo[length + i]) * 0.5;
    };
    double sum = 0;
    for (std::ptrdiff_t i = 0; i < length; ++i) {
        if (!std::isfinite(stereo[i]) || !std::isfinite(stereo[length + i]))
            throw std::invalid_argument("separation input must be finite");
        sum += reference(i);
    }
    const double reference_mean = sum / length;
    double squared = 0;
    for (std::ptrdiff_t i = 0; i < length; ++i) {
        const double delta = reference(i) - reference_mean;
        squared += delta * delta;
    }
    const float mean = static_cast<float>(reference_mean);
    // Unlike the unbiased Torch estimator for one sample, keep that case finite.
    const float scale = static_cast<float>(length > 1 ? std::sqrt(squared / (length - 1)) : 0)
        + 1e-8f;

    // A shifted TensorChunk starts at 'shift' in the zero-padded source.
    // Its first 'lead' samples precede the original signal and are trimmed
    // after merging. Window padding reads the original backing data directly.
    const std::ptrdiff_t lead = shift < 0 ? 0 : max_shift - shift;
    const auto shifted_length = lead + length;
    std::vector<float> merged(stereo.size());
    std::vector<float> weights(length);
    std::vector<float> input(2 * window);
    for (std::ptrdiff_t offset = 0; offset < shifted_length; offset += stride) {
        const auto count = std::min(window, shifted_length - offset);
        const auto trim = (window - count) / 2;
        const auto source_start = offset - trim - lead;
        const auto first = std::max<std::ptrdiff_t>(0, -source_start);
        const auto last = std::min(window, length - source_start);
        std::fill(input.begin(), input.end(), 0.0f);
        for (std::ptrdiff_t c = 0; c < 2; ++c) {
            for (auto i = first; i < last; ++i) {
                input[c * window + i] = (stereo[c * length + source_start + i] - mean) / scale;
            }
        }

        const auto output = run(input);
        if (output.size() != input.size())
            throw std::runtime_error("separation callback returned wrong window size");
        if (!std::all_of(output.begin(), output.end(), [](float x) { return std::isfinite(x); }))
            throw std::runtime_error("separation callback returned non-finite data");

        // Equivalent to overlap-add then discarding the leading shifted
        // samples. Use the prefix of the full triangle for a short tail.
        for (auto i = std::max<std::ptrdiff_t>(0, lead - offset); i < count; ++i) {
            const auto target = offset + i - lead;
            const float weight = static_cast<float>(std::min(i + 1, window - i)) / (window / 2);
            weights[target] += weight;
            for (std::ptrdiff_t c = 0; c < 2; ++c) {
                merged[c * length + target] += weight * output[c * window + trim + i];
            }
        }
    }
    for (std::ptrdiff_t i = 0; i < length; ++i) {
        for (std::ptrdiff_t c = 0; c < 2; ++c) {
            auto& x = merged[c * length + i];
            x = (x / weights[i]) * scale + mean;
        }
    }
    return merged;
}
}
