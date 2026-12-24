#pragma once
#include <onnxruntime_c_api.h>
#include <filesystem>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <string>
namespace v2m {
// mode 0=CPU, 1=CUDA required, 2=try CUDA then recreate the session on CPU.
template<class Configure>
OrtSession* new_session(const OrtApi& api,OrtEnv* env,const std::filesystem::path& model,int mode,Configure configure) {
    auto check=[&](OrtStatus* e){
        if(!e)return;
        std::unique_ptr<OrtStatus,decltype(api.ReleaseStatus)> owner(e,api.ReleaseStatus);
        throw std::runtime_error(api.GetErrorMessage(e));
    };
    auto make=[&](bool gpu){
        OrtSessionOptions* so=nullptr;
        check(api.CreateSessionOptions(&so));
        std::unique_ptr<OrtSessionOptions,decltype(api.ReleaseSessionOptions)> options(so,api.ReleaseSessionOptions);
        configure(so);
        if(gpu){
            OrtCUDAProviderOptionsV2* ptr=nullptr;
            check(api.CreateCUDAProviderOptions(&ptr));
            std::unique_ptr<OrtCUDAProviderOptionsV2,decltype(api.ReleaseCUDAProviderOptions)> guard(ptr,api.ReleaseCUDAProviderOptions);
            check(api.SessionOptionsAppendExecutionProvider_CUDA_V2(so,ptr));
        }
        OrtSession* session=nullptr;check(api.CreateSession(env,model.c_str(),so,&session));return session;
    };
    if(mode!=0){
        try{return make(true);}catch(const std::runtime_error& e){
            if(mode==1)throw std::runtime_error(std::string("CUDA session unavailable: ")+e.what());
            std::cerr<<"stage:CUDA unavailable; using CPU\n";
        }
    }
    return make(false);
}
}
