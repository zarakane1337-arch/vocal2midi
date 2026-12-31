// UMX-L ONNX vocals spectrum inference + C++ spectral DSP.
// Open-Unmix UMX-L weights: Fabian-Robert Stoter, Antoine Liutkus, CC BY-NC-SA 4.0.
// Reference algorithm: https://github.com/sigsep/open-unmix-pytorch (MIT).
#include "umxl.hpp"
#include "provider.hpp"
#include <onnxruntime_c_api.h>
#ifndef NOMINMAX
#define NOMINMAX
#endif
#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include <algorithm>
#include <array>
#include <atomic>

#include <cmath>
#include <complex>
#include <filesystem>
#include <iostream>
#include <limits>
#include <memory>
#include <mutex>
#include <stdexcept>
#include <thread>
#include <vector>
namespace v2m {
namespace {
using F=std::complex<float>;
using D=std::complex<double>;
namespace fs=std::filesystem;
constexpr int N=4096,H=1024,B=2049,TW=300;
constexpr double PI=3.1415926535897932384626433832795;
template<class Fn> void parallel(size_t jobs,size_t threads,Fn fn){
    std::atomic_size_t next{0};std::atomic_bool bad{false};
    std::exception_ptr error;std::mutex guard;
    std::vector<std::thread> workers;
    workers.reserve(std::min(jobs,threads));
    try{
        for(size_t i=0;i<std::min(jobs,threads);++i)workers.emplace_back([&]{
            try{for(size_t j;(j=next.fetch_add(1))<jobs&&!bad;)fn(j);}
            catch(...){std::lock_guard<std::mutex> lock(guard);if(!error)error=std::current_exception();bad=true;}
        });
    }catch(...){
        bad=true;for(auto& t:workers)t.join();throw;
    }
    for(auto& t:workers)t.join();
    if(error)std::rethrow_exception(error);
}
struct FFT {
    std::array<int,N> reversed{};
    std::array<D,N/2> roots{};
    std::array<float,N> hann{};
    FFT(){
        for(int i=1;i<N;++i)reversed[i]=(reversed[i/2]>>1)|((i&1)*(N/2));
        for(int k=0;k<N/2;++k){const auto a=-2*PI*k/N;roots[k]={std::cos(a),std::sin(a)};}
        for(int i=0;i<N;++i)hann[i]=float(.5-.5*std::cos(2*PI*i/N));
    }
    void transform(std::array<D,N>& a,bool inv)const{
        for(int i=0;i<N;++i)if(i<reversed[i])std::swap(a[i],a[reversed[i]]);
        for(int l=2;l<=N;l*=2)for(int s=0;s<N;s+=l)for(int j=0;j<l/2;++j){
            D x=a[s+j], y=a[s+j+l/2]*(inv?std::conj(roots[j*N/l]):roots[j*N/l]);
            a[s+j]=x+y;a[s+j+l/2]=x-y;
        }
    }
};
size_t idx(size_t c,size_t b,size_t f,size_t nf){return (c*B+b)*nf+f;}
// Torch STFT defaults: centered, reflect-padded, periodic Hann, unnormalized FFT, Nyquist included.
void stft(const FFT& fft,const std::vector<float>& audio,size_t n,size_t nf,std::vector<F>& spec,std::vector<float>& mag,size_t threads){
    parallel(2*nf,threads,[&](size_t q){
        size_t c=q/nf,t=q%nf;
        std::array<D,N> buf;
        for(int i=0;i<N;++i){
            auto j=ptrdiff_t(t*H)+i-N/2; if(j<0)j=-j;else if(j>=ptrdiff_t(n))j=2*ptrdiff_t(n-1)-j;
            if(j<0||j>=ptrdiff_t(n))throw std::runtime_error("invalid reflect pad");
            buf[i]=double(audio[c*n+size_t(j)]*fft.hann[i]);
        }
        fft.transform(buf,false);
        for(int k=0;k<B;++k){
            F z(float(buf[k].real()),k==0||k==N/2?0.f:float(buf[k].imag()));
            size_t l=idx(c,k,t,nf);spec[l]=z;mag[l]=std::abs(z);
        }
    });
}
struct Session {
    HMODULE dll{};
    const OrtApi* a{};
    OrtEnv* env{};OrtSessionOptions* options{};OrtSession* session{};OrtMemoryInfo* mem{};
    void check(OrtStatus* s){
        if(!s)return;
        std::unique_ptr<OrtStatus,decltype(a->ReleaseStatus)> guard(s,a->ReleaseStatus);
        throw std::runtime_error(a->GetErrorMessage(s));
    }
    void cleanup() noexcept {
        if(a){if(mem)a->ReleaseMemoryInfo(mem);if(session)a->ReleaseSession(session);if(options)a->ReleaseSessionOptions(options);if(env)a->ReleaseEnv(env);}
        if(dll)FreeLibrary(dll);
    }
    Session(const fs::path& model,int threads){
        try {
            std::wstring exe(32768,L'\0');
            auto n=GetModuleFileNameW(nullptr,exe.data(),static_cast<DWORD>(exe.size()));
            if(!n||n>=exe.size())throw std::runtime_error("Cannot locate UMXL runtime DLL");
            exe.resize(n);
            auto runtime=fs::path(exe).parent_path()/L"onnxruntime.dll";
            dll=LoadLibraryExW(runtime.c_str(),nullptr,LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR|LOAD_LIBRARY_SEARCH_DEFAULT_DIRS);
            if(!dll)throw std::runtime_error("onnxruntime.dll load failed");
            auto get=reinterpret_cast<decltype(&OrtGetApiBase)>(reinterpret_cast<void*>(GetProcAddress(dll,"OrtGetApiBase")));
            if(!get||!(a=get()->GetApi(ORT_API_VERSION)))throw std::runtime_error("ORT C API mismatch");
            check(a->CreateEnv(ORT_LOGGING_LEVEL_WARNING,"umxl_native",&env));
            session=new_session(*a,env,model,[&](OrtSessionOptions* so){
                check(a->SetIntraOpNumThreads(so,threads));check(a->SetInterOpNumThreads(so,1));
                check(a->SetSessionExecutionMode(so,ORT_SEQUENTIAL));
                check(a->SetSessionGraphOptimizationLevel(so,ORT_ENABLE_ALL));
            });
            size_t in=0,out=0;check(a->SessionGetInputCount(session,&in));check(a->SessionGetOutputCount(session,&out));
            if(in!=1||out!=1)throw std::runtime_error("Expected UMX-L single magnitude input/output model, not Demucs");
            for(bool is_input:{true,false}){
                OrtTypeInfo* raw=nullptr;
                check(is_input?a->SessionGetInputTypeInfo(session,0,&raw):a->SessionGetOutputTypeInfo(session,0,&raw));
                std::unique_ptr<OrtTypeInfo,decltype(a->ReleaseTypeInfo)> owner(raw,a->ReleaseTypeInfo);
                const OrtTensorTypeAndShapeInfo* info=nullptr;check(a->CastTypeInfoToTensorInfo(raw,&info));
                if(!info)throw std::runtime_error("Expected UMX-L FP32 magnitude tensor");
                size_t rank=0;check(a->GetDimensionsCount(info,&rank));
                std::array<int64_t,4> dims{};
                ONNXTensorElementDataType type; check(a->GetTensorElementType(info,&type));
                if(rank!=4||type!=ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT)
                    throw std::runtime_error("Expected UMX-L FP32 rank-4 tensor [1,2,2049,frames]");
                check(a->GetDimensions(info,dims.data(),4));
                if(dims[0]!=1||dims[1]!=2||dims[2]!=B||dims[3]>=0)
                    throw std::runtime_error("UMX-L requires dynamic frame shape [1,2,2049,frames]; fixed-length export rejected");
            }
            check(a->CreateCpuMemoryInfo(OrtArenaAllocator,OrtMemTypeDefault,&mem));
        }catch(...){cleanup();throw;}
    }
    ~Session(){cleanup();}
    Session(const Session&)=delete;Session& operator=(const Session&)=delete;
    std::vector<float> run(std::vector<float>& input,size_t nf){
        std::array<int64_t,4> shape{1,2,B,int64_t(nf)};OrtValue* in=nullptr;OrtValue* out=nullptr;
        check(a->CreateTensorWithDataAsOrtValue(mem,input.data(),input.size()*sizeof(float),shape.data(),shape.size(),ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT,&in));
        std::unique_ptr<OrtValue,decltype(a->ReleaseValue)> input_guard(in,a->ReleaseValue);
        const OrtValue* iv[]={in};const char* names[]={"mix_magnitude"};const char* outputs[]={"vocals_magnitude"};
        auto status=a->Run(session,nullptr,names,iv,1,outputs,1,&out);
        std::unique_ptr<OrtValue,decltype(a->ReleaseValue)> output_guard(out,a->ReleaseValue);check(status);
        OrtTensorTypeAndShapeInfo* info=nullptr;check(a->GetTensorTypeAndShape(out,&info));
        std::unique_ptr<OrtTensorTypeAndShapeInfo,decltype(a->ReleaseTensorTypeAndShapeInfo)> guard(info,a->ReleaseTensorTypeAndShapeInfo);
        size_t nd=0;check(a->GetDimensionsCount(info,&nd));if(nd!=4)throw std::runtime_error("rank");
        std::array<int64_t,4> dims{};check(a->GetDimensions(info,dims.data(),4));
        ONNXTensorElementDataType typ;check(a->GetTensorElementType(info,&typ));
        if(dims!=shape||typ!=ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT)throw std::runtime_error("shape/type");
        void* raw=nullptr;check(a->GetTensorMutableData(out,&raw));auto data=static_cast<float*>(raw);
        if(!data)throw std::runtime_error("UMX-L empty tensor data");
        return {data,data+input.size()};
    }
};
struct Cov {
    double a=0,d=0;D b{};
    void add(D x,D y){a+=std::norm(x);d+=std::norm(y);b+=x*std::conj(y);}
    void div(double weight){a/=weight;d/=weight;b/=weight;}
};
struct Pair {D l{},r{};double v=0;};
Pair prep(F l,F r,float ml,float mr,double scale){
    if(!std::isfinite(ml)||!std::isfinite(mr)||ml<0||mr<0)throw std::runtime_error("invalid mask magnitude");
    Pair s;
    s.l=std::polar(double(ml),std::atan2(double(l.imag()),double(l.real())))/scale;
    s.r=std::polar(double(mr),std::atan2(double(r.imag()),double(r.real())))/scale;
    s.v=(std::norm(s.l)+std::norm(s.r))*.5;return s;
}
// Official UMX-L defaults: 300 frames per independent Wiener block, residual
// initial estimate, one EM iteration, scaled mix, eps=1e-10, regularization=sqrt(eps).
// Each block is independent. Double matrices are used for stability.
void wiener(std::vector<F>& spec,const std::vector<float>& est,size_t nf,size_t threads){
    size_t blocks=(nf+TW-1)/TW;
    parallel(blocks,threads,[&](size_t block){
        auto start=block*TW,end=std::min(nf,start+TW);
        double peak=0;
        for(size_t k=0;k<B;++k)for(size_t f=start;f<end;++f)for(size_t c=0;c<2;++c)
            peak=std::max(peak,double(std::abs(spec[idx(c,k,f,nf)])));
        double scale=std::max(1.,peak/10.);
        std::array<Pair,TW> s0{},s1{};
        for(size_t k=0;k<B;++k){
            Cov a,b;double w0=1e-10,w1=1e-10;
            for(size_t f=start;f<end;++f){
                auto il=idx(0,k,f,nf),ir=idx(1,k,f,nf);auto n=f-start;
                auto l=spec[il],r=spec[ir];
                s0[n]=prep(l,r,est[il],est[ir],scale);
                s1[n].l=D(l)/scale-s0[n].l;s1[n].r=D(r)/scale-s0[n].r;
                s1[n].v=.5*(std::norm(s1[n].l)+std::norm(s1[n].r));
                a.add(s0[n].l,s0[n].r);b.add(s1[n].l,s1[n].r);
                w0+=s0[n].v;w1+=s1[n].v;
            }
            a.div(w0);b.div(w1);
            for(size_t f=start;f<end;++f){
                auto il=idx(0,k,f,nf),ir=idx(1,k,f,nf),n=f-start;
                double v0=s0[n].v,v1=s1[n].v;
                double c0=1e-5+v0*a.a+v1*b.a,c1=1e-5+v0*a.d+v1*b.d;
                D c=v0*a.b+v1*b.b;
                const double det=c0*c1-std::norm(c);
                if(!(det>0))throw std::runtime_error("non-positive mixture covariance");
                D l=spec[il],r=spec[ir];
                D q0=(c1*l-c*r)/det,q1=(-std::conj(c)*l+c0*r)/det;
                D yl=v0*(a.a*q0+a.b*q1),yr=v0*(std::conj(a.b)*q0+a.d*q1);
                spec[il]=F(yl);spec[ir]=F(yr);
            }
        }
    });
}
std::vector<float> istft(const FFT& fft,const std::vector<F>& spec,size_t n,size_t nf,size_t threads){
    constexpr size_t step=128;
    size_t blocks=(nf+step-1)/step;
    // Partial OLA arrays contain only their own frame range; summation ordered.
    std::vector<std::vector<double>> sums(2*blocks);
    parallel(2*blocks,threads,[&](size_t q){
        size_t c=q/blocks,b=q%blocks,t0=b*step,t1=std::min(nf,t0+step);
        auto& local=sums[q];local.assign((t1-t0-1)*H+N,0.);
        std::array<D,N> buf;
        for(size_t t=t0;t<t1;++t){
            for(size_t k=0;k<B;++k)buf[k]=D(spec[idx(c,k,t,nf)]);
            for(size_t k=1;k<N/2;++k)buf[N-k]=std::conj(buf[k]);
            fft.transform(buf,true);
            size_t offset=(t-t0)*H;
            for(size_t k=0;k<N;++k)local[offset+k]+=buf[k].real()*fft.hann[k]/N;
        }
    });
    std::vector<double> env(n+N,0);
    for(size_t t=0;t<nf;++t)for(size_t i=0;i<N;++i)env[t*H+i]+=double(fft.hann[i])*fft.hann[i];
    std::vector<float> result(2*n);
    parallel(2,threads,[&](size_t c){
        std::vector<double> y(n+N,0.);
        for(size_t b=0;b<blocks;++b){
            auto& v=sums[c*blocks+b];size_t i=b*step*H;
            for(auto x:v)y[i++]+=x;
        }
        for(size_t i=0;i<n;++i){const auto j=i+N/2;if(env[j]<1e-10)throw std::runtime_error("zero overlap envelope");result[c*n+i]=float(y[j]/env[j]);}
    });
    return result;
}
} // namespace
std::string ort_provider_report() {
    std::wstring exe(32768, L'\0');
    auto n = GetModuleFileNameW(nullptr, exe.data(), static_cast<DWORD>(exe.size()));
    if (!n || n >= exe.size()) throw std::runtime_error("Cannot locate UMXL runtime DLL");
    exe.resize(n);
    const auto runtime = fs::path(exe).parent_path() / L"onnxruntime.dll";
    HMODULE dll = LoadLibraryExW(runtime.c_str(), nullptr,
        LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_DEFAULT_DIRS);
    if (!dll) throw std::runtime_error("onnxruntime.dll load failed");
    try {
        auto get = reinterpret_cast<decltype(&OrtGetApiBase)>(reinterpret_cast<void*>(GetProcAddress(dll, "OrtGetApiBase")));
        if (!get || !get()->GetApi(ORT_API_VERSION)) throw std::runtime_error("ORT C API mismatch");
        const auto& api = *get()->GetApi(ORT_API_VERSION);
        const auto result = available_providers(api);
        FreeLibrary(dll);
        return result;
    } catch (...) {
        FreeLibrary(dll);
        throw;
    }
}

size_t umxl_max_frames() {
    // Full-track bidirectional LSTM cannot be arbitrarily chunked without changing results.
    // This preflight limit is intentionally conservative and rejects before WAV allocation.
    constexpr size_t hard=44100ull*600;
    MEMORYSTATUSEX ms{};ms.dwLength=sizeof(ms);
    if(!GlobalMemoryStatusEx(&ms))throw std::runtime_error("Cannot determine available memory for UMX-L");
    constexpr unsigned long long reserve=512ull*1024*1024;
    const auto available=std::min(ms.ullAvailPhys,ms.ullAvailPageFile);
    if(available<=reserve)return 0;
    return std::min(hard,size_t((available-reserve)/200ull));
}
int umxl_default_threads(){
    auto n=std::thread::hardware_concurrency();return int(std::min(16u,std::max(1u,n)));
}
std::vector<float> separate_umxl(std::vector<float> input,const fs::path& model,int requestedThreads) {
    if(input.size()%2)throw std::invalid_argument("UMX-L expects planar stereo");
    const size_t n=input.size()/2;
    if(n<=N/2)throw std::runtime_error("UMX-L needs more than 2048 samples for reflect padding");
    if(n>44100ull*600)throw std::runtime_error("UMX-L maximum full-track input is 10 minutes; split a longer source before conversion");
    if(n>umxl_max_frames())throw std::runtime_error("UMX-L full-track input exceeds available-memory safety limit; close other apps or split the recording");
    if(requestedThreads<0||requestedThreads>16)throw std::invalid_argument("UMX-L threads must be 1..16 (0=automatic)");
    const int threads=requestedThreads?requestedThreads:umxl_default_threads();
    if(!fs::is_regular_file(model))throw std::runtime_error("UMX-L model file is missing");
    if(!std::all_of(input.begin(),input.end(),[](float v){return std::isfinite(v);}))
        throw std::runtime_error("UMX-L expects finite input samples");
    const size_t nf=n/H+1;
    std::vector<float> estimate;
    std::cerr<<"stage:UMXL STFT\n";
    FFT fft;std::vector<F> spec(2*B*nf);std::vector<float> mag(spec.size());
    stft(fft,input,n,nf,spec,mag,threads);
    {
        std::cerr<<"stage:UMXL session\n";
        Session session(model,threads);
        std::cerr<<"stage:UMXL inference\n";
        estimate=session.run(mag,nf);
    }
    decltype(mag){}.swap(mag);
    std::cerr<<"stage:UMXL Wiener\n";
    wiener(spec,estimate,nf,threads);decltype(estimate){}.swap(estimate);
    std::cerr<<"stage:UMXL inverse STFT\n";
    auto result=istft(fft,spec,n,nf,threads);
    // Exact, sustained digital silence is intentional. Mask only runs at least 20 ms,
    // not single waveform zero crossings; prevents low-level window-edge leakage.
    preserve_umxl_silence(input,result);
    if(!std::all_of(result.begin(),result.end(),[](float v){return std::isfinite(v);}))
        throw std::runtime_error("Non-finite UMX-L output");
    return result;
}
void preserve_umxl_silence(const std::vector<float>& input,std::vector<float>& output){
    if(input.size()!=output.size()||input.size()%2)throw std::invalid_argument("silence mask size mismatch");
    auto n=input.size()/2;
    for(size_t i=0;i<n;){
        if(input[i]!=0.f||input[n+i]!=0.f){++i;continue;}
        auto begin=i++;while(i<n&&input[i]==0.f&&input[n+i]==0.f)++i;
        if(i-begin>=882){std::fill(output.begin()+begin,output.begin()+i,0.f);std::fill(output.begin()+n+begin,output.begin()+n+i,0.f);}
    }
}
} // namespace v2m
