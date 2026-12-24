#include "v2m.hpp"

#ifndef NOMINMAX
#define NOMINMAX
#endif
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <onnxruntime_c_api.h>
#include "provider.hpp"

#include <algorithm>
#include <cmath>
#include <memory>
#include <stdexcept>
#include <string>
#include <type_traits>

namespace v2m {
namespace {
namespace fs = std::filesystem;
constexpr size_t hop = 256;
constexpr size_t window_frames = 1875;
constexpr size_t left_frames = 11;
constexpr size_t lookahead_frames = 10;

fs::path runtime_path() {
    std::wstring exe(32768, L'\0');
    const DWORD n = GetModuleFileNameW(nullptr, exe.data(), static_cast<DWORD>(exe.size()));
    if (!n || n >= exe.size()) {
        throw std::runtime_error("Cannot resolve the executable directory for ONNX Runtime");
    }
    exe.resize(n);
    return fs::path(exe).parent_path() / L"onnxruntime.dll";
}

struct ModuleCloser {
    void operator()(HMODULE module) const noexcept { FreeLibrary(module); }
};

class Runtime {
    std::unique_ptr<std::remove_pointer_t<HMODULE>, ModuleCloser> module_;

public:
    const OrtApi& api;

    Runtime()
        : module_(LoadLibraryExW(runtime_path().c_str(), nullptr,
                                 LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_DEFAULT_DIRS)),
          api(resolve()) {}

    void check(OrtStatus* status) const {
        if (!status) return;
        const std::unique_ptr<OrtStatus, decltype(api.ReleaseStatus)> guard(status, api.ReleaseStatus);
        throw std::runtime_error(std::string("ONNX Runtime: ") + api.GetErrorMessage(status));
    }

private:
    const OrtApi& resolve() const {
        if (!module_) {
            const DWORD error = GetLastError();
            throw std::runtime_error("Cannot load the bundled onnxruntime.dll (Windows error " +
                                     std::to_string(error) + ")");
        }
        const FARPROC symbol = GetProcAddress(module_.get(), "OrtGetApiBase");
        if (!symbol) throw std::runtime_error("onnxruntime.dll does not export OrtGetApiBase");
        // Windows documents conversion from FARPROC to the export's declared signature.
        const auto base = reinterpret_cast<decltype(&OrtGetApiBase)>(reinterpret_cast<void*>(symbol))();
        const auto api_ptr = base ? base->GetApi(ORT_API_VERSION) : nullptr;
        if (!api_ptr) throw std::runtime_error("onnxruntime.dll is incompatible with the ONNX Runtime headers");
        return *api_ptr;
    }
};

void* frame_data(const Runtime& rt, OrtValue* value, size_t expected, ONNXTensorElementDataType expected_type) {
    const auto& api = rt.api;
    OrtTensorTypeAndShapeInfo* raw_shape = nullptr;
    rt.check(api.GetTensorTypeAndShape(value, &raw_shape));
    const std::unique_ptr<OrtTensorTypeAndShapeInfo, decltype(api.ReleaseTensorTypeAndShapeInfo)>
        shape(raw_shape, api.ReleaseTensorTypeAndShapeInfo);
    ONNXTensorElementDataType type;
    size_t rank;
    rt.check(api.GetTensorElementType(shape.get(), &type));
    rt.check(api.GetDimensionsCount(shape.get(), &rank));
    if (type != expected_type || rank != 2) {
        throw std::runtime_error("SwiftF0 returned an unexpected output tensor type or rank");
    }
    int64_t dims[2];
    rt.check(api.GetDimensions(shape.get(), dims, 2));
    if (dims[0] != 1 || dims[1] < 0 || static_cast<size_t>(dims[1]) != expected) {
        throw std::runtime_error("SwiftF0 returned an unexpected output tensor shape");
    }
    void* raw = nullptr;
    rt.check(api.GetTensorMutableData(value, &raw));
    return raw;
}
}  // namespace

std::vector<Frame> infer(const fs::path& model, const std::vector<float>& audio, float fmin, float fmax, int device) {
    constexpr float model_min = 46.875f;
    constexpr float model_max = 2093.75f;
    if (std::isnan(fmin) || std::isnan(fmax)) throw std::invalid_argument("Pitch bounds cannot be NaN");
    fmin = std::max(fmin, model_min);
    fmax = std::min(fmax, model_max);
    const double bin_ratio = std::pow(static_cast<double>(model_max) / model_min, 1.0 / 94);
    if (!(fmin < fmax && fmax >= fmin * bin_ratio)) {
        throw std::invalid_argument("Pitch bounds must span at least one SwiftF0 bin within 46.875–2093.75 Hz");
    }
    if (audio.empty() || !std::all_of(audio.begin(), audio.end(), [](float x) { return std::isfinite(x); })) {
        throw std::invalid_argument("SwiftF0 expects nonempty, finite 16 kHz mono audio");
    }

    const Runtime rt;
    const auto& api = rt.api;
    OrtEnv* raw_env = nullptr;
    rt.check(api.CreateEnv(ORT_LOGGING_LEVEL_WARNING, "vocal2midi", &raw_env));
    const std::unique_ptr<OrtEnv, decltype(api.ReleaseEnv)> env(raw_env, api.ReleaseEnv);
    const std::unique_ptr<OrtSession,decltype(api.ReleaseSession)> session(
        new_session(api,env.get(),model,device,[](OrtSessionOptions*){}),api.ReleaseSession);
    OrtMemoryInfo* raw_memory = nullptr;
    rt.check(api.CreateCpuMemoryInfo(OrtArenaAllocator, OrtMemTypeDefault, &raw_memory));
    const std::unique_ptr<OrtMemoryInfo, decltype(api.ReleaseMemoryInfo)> memory(raw_memory, api.ReleaseMemoryInfo);

    using Tensor = std::unique_ptr<OrtValue, decltype(api.ReleaseValue)>;
    const auto tensor = [&](float* data, size_t count, const int64_t* dims, size_t rank) {
        OrtValue* raw = nullptr;
        rt.check(api.CreateTensorWithDataAsOrtValue(memory.get(), data, count * sizeof(float), dims, rank,
                                                   ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT, &raw));
        return Tensor(raw, api.ReleaseValue);
    };
    const int64_t scalar_shape[] = {1};
    const auto min_input = tensor(&fmin, 1, scalar_shape, 0);
    const auto max_input = tensor(&fmax, 1, scalar_shape, 0);
    const char* input_names[] = {"audio", "fmin", "fmax"};
    const char* output_names[] = {"pitch", "confidence"};

    const size_t count = std::max<size_t>(1, audio.size() / hop);
    std::vector<Frame> frames;
    frames.reserve(count);
    double previous_power = 0;
    for (size_t start = 0; start < count; start += window_frames) {
        const size_t end = std::min(count, start + window_frames);
        const size_t left = start - std::min(start, left_frames);
        const size_t window_end = end < count ? std::min(audio.size(), (end + lookahead_frames) * hop)
                                              : audio.size();
        const size_t samples = window_end - left * hop;
        const int64_t audio_shape[] = {1, static_cast<int64_t>(samples)};
        // The ORT tensor wrapper requires a mutable pointer, but Run treats inputs as const.
        auto signal = tensor(const_cast<float*>(audio.data() + left * hop), samples, audio_shape, 2);
        const OrtValue* inputs[] = {signal.get(), min_input.get(), max_input.get()};
        OrtValue* raw_outputs[] = {nullptr, nullptr};
        auto* status = api.Run(session.get(), nullptr, input_names, inputs, 3, output_names, 2, raw_outputs);
        const Tensor pitch(raw_outputs[0], api.ReleaseValue);
        const Tensor confidence(raw_outputs[1], api.ReleaseValue);
        rt.check(status);
        const auto expected = std::max<size_t>(1, samples / hop);
        const auto* pitches = static_cast<const double*>(
            frame_data(rt, pitch.get(), expected, ONNX_TENSOR_ELEMENT_DATA_TYPE_DOUBLE));
        const auto* confidences = static_cast<const float*>(
            frame_data(rt, confidence.get(), expected, ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT));
        for (size_t i = start; i < end; ++i) {
            double power = 0;
            double peak = 0;
            for (size_t j = i * hop, last = std::min(audio.size(), j + hop); j < last; ++j) {
                const double x = audio[j];
                power += x * x;
                peak = std::max(peak, std::abs(x));
            }
            const double loudness = 20 * std::log10(std::max(std::sqrt((previous_power + power) / (2 * hop)), 1e-7));
            const size_t offset = i - left;
            frames.push_back({pitches[offset], peak < 1e-3 ? 0.0 : confidences[offset], loudness});
            previous_power = power;
        }
    }
    return frames;
}
}  // namespace v2m
