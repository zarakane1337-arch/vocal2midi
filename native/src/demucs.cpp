#include "demucs.hpp"

#ifndef NOMINMAX
#define NOMINMAX
#endif
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <onnxruntime_c_api.h>
#include "provider.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <stdexcept>
#include <string>
#include <type_traits>

namespace v2m {
namespace {
namespace fs = std::filesystem;
constexpr std::array<int64_t, 3> wave_shape = {1, 2, 343980};
constexpr std::array<int64_t, 4> spec_shape = {1, 4, 2048, 336};
constexpr size_t wave_count = 2 * 343980;
constexpr size_t spec_count = 4 * 2048 * 336;

struct ModuleCloser {
    void operator()(HMODULE module) const noexcept { FreeLibrary(module); }
};
using Module = std::unique_ptr<std::remove_pointer_t<HMODULE>, ModuleCloser>;

Module load_runtime() {
    std::wstring exe(32768, L'\0');
    const DWORD n = GetModuleFileNameW(nullptr, exe.data(), static_cast<DWORD>(exe.size()));
    if (!n || n >= exe.size()) throw std::runtime_error("Cannot resolve the ONNX Runtime DLL directory");
    exe.resize(n);
    const fs::path runtime = fs::path(exe).parent_path() / L"onnxruntime.dll";
    const HMODULE module = LoadLibraryExW(runtime.c_str(), nullptr,
                                          LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_DEFAULT_DIRS);
    if (!module) {
        const DWORD error = GetLastError();
        throw std::runtime_error("Cannot load the bundled onnxruntime.dll (Windows error " +
                                 std::to_string(error) + ")");
    }
    return Module(module);
}

const OrtApi& runtime_api(HMODULE module) {
    const auto symbol = GetProcAddress(module, "OrtGetApiBase");
    if (!symbol) throw std::runtime_error("onnxruntime.dll does not export OrtGetApiBase");
    const auto* base = reinterpret_cast<decltype(&OrtGetApiBase)>(reinterpret_cast<void*>(symbol))();
    const auto* api = base ? base->GetApi(ORT_API_VERSION) : nullptr;
    if (!api) throw std::runtime_error("onnxruntime.dll is incompatible with the ONNX Runtime headers");
    return *api;
}
}  // namespace

struct VocalModel::Impl {
    Module module;
    const OrtApi& api;
    std::unique_ptr<OrtEnv, decltype(api.ReleaseEnv)> env;
    std::unique_ptr<OrtSession, decltype(api.ReleaseSession)> session;
    std::unique_ptr<OrtMemoryInfo, decltype(api.ReleaseMemoryInfo)> memory;
    using Tensor = std::unique_ptr<OrtValue, decltype(api.ReleaseValue)>;

    explicit Impl(const fs::path& model, int device)
        : module(load_runtime()), api(runtime_api(module.get())), env(nullptr, api.ReleaseEnv),
          session(nullptr, api.ReleaseSession), memory(nullptr, api.ReleaseMemoryInfo) {
        OrtEnv* raw_env = nullptr;
        check(api.CreateEnv(ORT_LOGGING_LEVEL_WARNING, "vocal2midi-demucs", &raw_env));
        env.reset(raw_env);

        session.reset(new_session(api,env.get(),model,device,[&](OrtSessionOptions* options){
            check(api.SetIntraOpNumThreads(options,4));
            check(api.SetSessionExecutionMode(options,ORT_SEQUENTIAL));
            check(api.AddSessionConfigEntry(options,"session.intra_op.allow_spinning","0"));
        }));
        OrtMemoryInfo* raw_memory = nullptr;
        check(api.CreateCpuMemoryInfo(OrtArenaAllocator, OrtMemTypeDefault, &raw_memory));
        memory.reset(raw_memory);
    }

    void check(OrtStatus* status) const {
        if (!status) return;
        const std::unique_ptr<OrtStatus, decltype(api.ReleaseStatus)> guard(status, api.ReleaseStatus);
        throw std::runtime_error(std::string("HTDemucs ONNX Runtime: ") + api.GetErrorMessage(status));
    }

    template<size_t Rank>
    Tensor input(const std::vector<float>& data, const std::array<int64_t, Rank>& shape) const {
        OrtValue* value = nullptr;
        // The ORT tensor wrapper takes a mutable pointer; Run treats inputs as read-only.
        check(api.CreateTensorWithDataAsOrtValue(memory.get(), const_cast<float*>(data.data()),
                                                  data.size() * sizeof(float), shape.data(), Rank,
                                                  ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT, &value));
        return Tensor(value, api.ReleaseValue);
    }

    template<size_t Rank>
    const float* output(const Tensor& value, const std::array<int64_t, Rank>& requested, const char* name) const {
        if (!value) throw std::runtime_error(std::string("HTDemucs did not return ") + name);
        OrtTensorTypeAndShapeInfo* raw_info = nullptr;
        check(api.GetTensorTypeAndShape(value.get(), &raw_info));
        const std::unique_ptr<OrtTensorTypeAndShapeInfo, decltype(api.ReleaseTensorTypeAndShapeInfo)>
            info(raw_info, api.ReleaseTensorTypeAndShapeInfo);
        ONNXTensorElementDataType type;
        size_t rank;
        check(api.GetTensorElementType(info.get(), &type));
        check(api.GetDimensionsCount(info.get(), &rank));
        if (type != ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT || rank != Rank) {
            throw std::runtime_error(std::string("HTDemucs returned an unexpected type or rank for ") + name);
        }
        std::array<int64_t, Rank> actual;
        check(api.GetDimensions(info.get(), actual.data(), Rank));
        if (actual != requested) {
            throw std::runtime_error(std::string("HTDemucs returned an unexpected shape for ") + name);
        }
        void* raw = nullptr;
        check(api.GetTensorMutableData(value.get(), &raw));
        return static_cast<const float*>(raw);
    }
};

VocalModel::VocalModel(const fs::path& model, int device) : impl(std::make_unique<Impl>(model,device)) {}
VocalModel::~VocalModel() = default;

std::vector<float> VocalModel::run(const std::vector<float>& wave) {
    const auto finite = [](float sample) { return std::isfinite(sample); };
    if (wave.size() != wave_count || !std::all_of(wave.begin(), wave.end(), finite)) {
        throw std::invalid_argument("HTDemucs expects 2 x 343980 finite planar audio samples");
    }
    auto spec = spectrum(wave);
    if (spec.size() != spec_count || !std::all_of(spec.begin(), spec.end(), finite)) {
        throw std::runtime_error("HTDemucs spectrum must be a finite 4 x 2048 x 336 tensor");
    }

    const auto wave_input = impl->input(wave, wave_shape);
    const auto spec_input = impl->input(spec, spec_shape);
    const OrtValue* inputs[] = {wave_input.get(), spec_input.get()};
    const char* input_names[] = {"wave", "spec"};
    const char* output_names[] = {"vocals_wave", "vocals_spec"};
    OrtValue* outputs[] = {nullptr, nullptr};
    auto* status = impl->api.Run(impl->session.get(), nullptr, input_names, inputs, 2, output_names, 2, outputs);
    const Impl::Tensor vocals_wave(outputs[0], impl->api.ReleaseValue);
    const Impl::Tensor vocals_spec(outputs[1], impl->api.ReleaseValue);
    impl->check(status);

    const auto* time = impl->output(vocals_wave, wave_shape, output_names[0]);
    const auto* frequency = impl->output(vocals_spec, spec_shape, output_names[1]);
    if (!std::all_of(time, time + wave_count, finite) || !std::all_of(frequency, frequency + spec_count, finite)) {
        throw std::runtime_error("HTDemucs model returned non-finite vocals");
    }
    if (frequency != spec.data()) std::copy_n(frequency, spec_count, spec.begin());
    auto vocals = inverse_spectrum(spec);
    if (vocals.size() != wave_count) throw std::runtime_error("HTDemucs inverse spectrum returned the wrong size");
    for (size_t i = 0; i < wave_count; ++i) {
        vocals[i] += time[i];
        if (!finite(vocals[i])) throw std::runtime_error("HTDemucs reconstruction returned non-finite vocals");
    }
    return vocals;
}
}  // namespace v2m
