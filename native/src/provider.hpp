#pragma once
#include <onnxruntime_c_api.h>
#include <filesystem>
#include <memory>
#include <stdexcept>
#include <string>
namespace v2m {
inline std::string available_providers(const OrtApi& api) {
    char** names = nullptr;
    int count = 0;
    auto status = api.GetAvailableProviders(&names, &count);
    if (status) {
        std::unique_ptr<OrtStatus, decltype(api.ReleaseStatus)> owner(status, api.ReleaseStatus);
        return std::string("unavailable (") + api.GetErrorMessage(status) + ")";
    }
    std::string result;
    for (int i = 0; i < count; ++i) {
        if (!result.empty()) result += ", ";
        result += names[i] ? names[i] : "<unnamed>";
    }
    api.ReleaseAvailableProviders(names, count);
    return result.empty() ? std::string("none") : result;
}

template<class Configure>
OrtSession* new_session(const OrtApi& api, OrtEnv* env, const std::filesystem::path& model, Configure configure) {
    auto check = [&](OrtStatus* e) {
        if (!e) return;
        std::unique_ptr<OrtStatus, decltype(api.ReleaseStatus)> owner(e, api.ReleaseStatus);
        throw std::runtime_error(api.GetErrorMessage(e));
    };
    OrtSessionOptions* so = nullptr;
    check(api.CreateSessionOptions(&so));
    std::unique_ptr<OrtSessionOptions, decltype(api.ReleaseSessionOptions)> options(so, api.ReleaseSessionOptions);
    configure(so);
    OrtSession* session = nullptr;
    check(api.CreateSession(env, model.c_str(), so, &session));
    return session;
}
}
