// Note segmentation adapted from SwiftF0 (swift_f0/music.py).
// MIT License
// Copyright (c) 2025-2026 Lars Nieradzik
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

#include "v2m.hpp"

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <limits>
#include <stdexcept>

namespace v2m {
namespace {
constexpr double frame_period = 256.0 / 16000;


std::size_t symmetric_index(std::ptrdiff_t i, std::ptrdiff_t n) {
    // Mirror including the edge sample, even if fewer than four frames exist.
    const auto period = 2 * n;
    i = (i % period + period) % period;
    return static_cast<std::size_t>(i < n ? i : period - 1 - i);
}

int midi_key(int cents) {
    // Python round() uses ties to even.
    const int lower = static_cast<int>(std::floor(cents / 100.0));
    const int fraction = cents - lower * 100;
    return lower + (fraction > 50 || (fraction == 50 && lower % 2 != 0));
}
}  // namespace

std::vector<Note> segment(const std::vector<Frame>& frames, const Options& opts) {
    const double note_penalty=opts.hold_seconds/frame_period, min_duration=opts.min_seconds, min_mean_confidence=opts.confidence;
    const auto n = frames.size();
    const double infinity = std::numeric_limits<double>::infinity();
    std::vector<double> pitch(n), weight(n);
    std::vector<int> cents;
    for (std::size_t t = 0; t < n; ++t) {
        const auto& frame = frames[t];
        if (!(frame.confidence >= 0 && frame.confidence <= 1)
            || !std::isfinite(frame.loudness)) {
            throw std::invalid_argument("invalid frame confidence or loudness");
        }
        if (std::isfinite(frame.hz) && frame.hz > 0) {
            pitch[t] = 69 + 12 * (std::log2(frame.hz) - std::log2(440.0));
            weight[t] = frame.confidence;
            cents.push_back(static_cast<int>(std::floor(100 * pitch[t] + 0.5)));
        }
    }
    if (cents.empty()) return {};
    std::sort(cents.begin(), cents.end());
    cents.erase(std::unique(cents.begin(), cents.end()), cents.end());

    // Maintain the cheapest open note for each candidate pitch and the best
    // complete score (with free gaps). Back pointers recover emitted segments.
    std::vector<double> open(cents.size(), infinity);
    std::vector<std::size_t> note_start(cents.size(), 0);
    struct Step { std::size_t previous; std::size_t candidate; };
    const auto gap = cents.size();
    std::vector<Step> steps(n + 1);
    double best = 0.0;
    const double quiet_allowance = 10 * std::log10(2.0);
    for (std::size_t t = 0; t < n; ++t) {
        const double level = frames[t].loudness;
        double left = level;
        double right = level;
        for (std::ptrdiff_t j = 1; j <= 4; ++j) {
            const auto i = static_cast<std::ptrdiff_t>(t);
            const auto count = static_cast<std::ptrdiff_t>(n);
            left = std::max(left, frames[symmetric_index(i - j, count)].loudness);
            right = std::max(right, frames[symmetric_index(i + j, count)].loudness);
        }
        const double c = std::clamp(weight[t], 0.01, 0.99);
        const double fixed_cost = -std::log(c / (1 - c)) +
            std::max(0.0, std::min(left, right) - level - quiet_allowance);

        const double start_cost = best + note_penalty;
        std::size_t winner = gap;
        for (std::size_t j = 0; j < cents.size(); ++j) {
            if (start_cost < open[j]) {
                open[j] = start_cost;
                note_start[j] = t;
            }
            const double error = std::abs(cents[j] / 100.0 - pitch[t]);
            open[j] += std::min(2.0, error) * weight[t] + fixed_cost;
            if (open[j] < best) {
                best = open[j];
                winner = j;
            }
        }
        steps[t + 1] = winner == gap ? Step{t, gap} : Step{note_start[winner], winner};
    }

    std::vector<Note> notes;
    double peak_db = -infinity;
    for (std::size_t end = n; end > 0;) {
        const auto [start, candidate] = steps[end];
        const auto length = end - start;
        if (candidate != gap && length * frame_period >= min_duration) {
            double sum_confidence = 0.0;
            double sum_db = 0.0;
            for (auto i = start; i < end; ++i) {
                sum_confidence += frames[i].confidence;
                sum_db += frames[i].loudness;
            }
            if (sum_confidence / length >= min_mean_confidence) {
                const int key = midi_key(cents[candidate]);
                if (key >= 0 && key <= 127) {
                    const double mean_db = sum_db / length;
                    peak_db = std::max(peak_db, mean_db);
                    notes.push_back({start * frame_period, end * frame_period, key, mean_db});
                }
            }
        }
        end = start;
    }
    for (auto& note : notes) {
        const double normalized = std::pow(10.0, (note.amplitude - peak_db) / 20);
        note.amplitude = std::round(1000 * normalized) / 1000;
    }
    std::reverse(notes.begin(), notes.end());
    return notes;
}
}  // namespace v2m
