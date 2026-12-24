#include "demucs.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <complex>
#include <stdexcept>

namespace v2m {
namespace {
constexpr int samples = 343980;
constexpr int nfft = 4096;
constexpr int hop = 1024;
constexpr int bins = nfft / 2; // Nyquist is not stored.
constexpr int frames = (samples + hop - 1) / hop;
constexpr int pad = 3 * hop / 2;
constexpr int trim = nfft / 2 + pad;
constexpr double pi = 3.14159265358979323846;
constexpr double ortho = 1.0 / 64.0; // 1 / sqrt(4096) in both directions.
using Complex = std::complex<double>;
using Frame = std::array<Complex, nfft>;

struct FftPlan {
    std::array<int, nfft> reversed{};
    std::array<Complex, bins> roots{};
    std::array<float, nfft> hann{};

    FftPlan() {
        for (int i = 1; i < nfft; ++i)
            reversed[i] = (reversed[i / 2] >> 1) | ((i & 1) * bins);
        for (int k = 0; k < bins; ++k) {
            const double theta = -2.0 * pi * k / nfft;
            roots[k] = {std::cos(theta), std::sin(theta)};
        }
        // Periodic Hann: the right endpoint would repeat the first sample
        // and is omitted. Store the window in FP32 as Torch does.
        for (int i = 0; i < nfft; ++i)
            hann[i] = static_cast<float>(0.5 - 0.5 * std::cos(2.0 * pi * i / nfft));
    }

    void compute(Frame& x, bool inverse) const {
        for (int i = 0; i < nfft; ++i)
            if (i < reversed[i]) std::swap(x[i], x[reversed[i]]);
        for (int len = 2; len <= nfft; len *= 2) {
            const int half = len / 2;
            const int step = nfft / len;
            for (int base = 0; base < nfft; base += len) {
                for (int j = 0; j < half; ++j) {
                    const auto root = roots[j * step];
                    const auto u = x[base + j];
                    const auto v = x[base + j + half] * (inverse ? std::conj(root) : root);
                    x[base + j] = u + v;
                    x[base + j + half] = u - v;
                }
            }
        }
    }
};

const FftPlan& plan() {
    static const FftPlan cache;
    return cache;
}

std::size_t spec_index(int plane, int bin, int frame) {
    return (std::size_t(plane) * bins + bin) * frames + frame;
}
} // namespace

std::vector<float> spectrum(const std::vector<float>& wave) {
    if (wave.size() != 2 * samples)
        throw std::invalid_argument("Demucs STFT expects 2 x 343980 samples");

    const auto& fft = plan();
    std::vector<float> out(4 * bins * frames);
    Frame frame{};
    for (int channel = 0; channel < 2; ++channel) {
        for (int t = 0; t < frames; ++t) {
            // Dropping two centered Torch STFT frames on either side leaves
            // every retained frame entirely within the outer reflected pad.
            for (int i = 0; i < nfft; ++i) {
                int src = t * hop + i - pad;
                if (src < 0) src = -src;
                else if (src >= samples) src = 2 * (samples - 1) - src;
                const float windowed = wave[channel * samples + src] * fft.hann[i];
                frame[i] = {windowed, 0};
            }
            fft.compute(frame, false);
            for (int k = 0; k < bins; ++k) {
                out[spec_index(2 * channel, k, t)] = static_cast<float>(frame[k].real() * ortho);
                out[spec_index(2 * channel + 1, k, t)] =
                    k == 0 ? 0.0f : static_cast<float>(frame[k].imag() * ortho);
            }
        }
    }
    return out;
}

std::vector<float> inverse_spectrum(const std::vector<float>& spec) {
    if (spec.size() != 4 * bins * frames)
        throw std::invalid_argument("Demucs iSTFT expects 4 x 2048 x 336 bins");

    const auto& fft = plan();
    std::vector<double> envelope(samples, 0.0);
    // Padded (zero) frames contribute to the Hann-squared normalization
    // even when they do not contribute to the output signal.
    for (int t = 0; t < frames + 4; ++t) {
        const int offset = t * hop - trim;
        for (int i = std::max(0, -offset); i < std::min(nfft, samples - offset); ++i) {
            const double win = fft.hann[i];
            envelope[offset + i] += win * win;
        }
    }

    std::vector<float> out(2 * samples);
    std::vector<double> sum(samples);
    Frame frame{};
    for (int channel = 0; channel < 2; ++channel) {
        std::fill(sum.begin(), sum.end(), 0.0);
        for (int t = 0; t < frames; ++t) {
            frame[0] = {spec[spec_index(2 * channel, 0, t)], 0.0};
            frame[bins] = {0.0, 0.0};
            for (int k = 1; k < bins; ++k) {
                frame[k] = {spec[spec_index(2 * channel, k, t)],
                            spec[spec_index(2 * channel + 1, k, t)]};
                frame[nfft - k] = std::conj(frame[k]);
            }
            fft.compute(frame, true);
            const int offset = (t + 2) * hop - trim;
            for (int i = std::max(0, -offset); i < std::min(nfft, samples - offset); ++i)
                sum[offset + i] += frame[i].real() * ortho * fft.hann[i];
        }
        for (int i = 0; i < samples; ++i)
            out[channel * samples + i] = static_cast<float>(sum[i] / envelope[i]);
    }
    return out;
}
} // namespace v2m
