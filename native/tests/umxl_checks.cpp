#include "umxl.hpp"
#include <algorithm>
#include <stdexcept>
#include <vector>
int main(){
    using namespace v2m;
    if(umxl_default_threads()<1||umxl_default_threads()>16||umxl_max_frames()>44100ull*600)return 1;
    constexpr size_t n=2000;
    std::vector<float> src(2*n,0.25f),dst(2*n,0.125f);
    for(size_t i=30;i<1000;++i)src[i]=src[n+i]=0.f;
    src[1500]=src[n+1500]=0.f; // isolated waveform zero crossing is not silence
    preserve_umxl_silence(src,dst);
    if(dst[29]!=0.125f||dst[30]!=0.f||dst[n+999]!=0.f||dst[1000]!=0.125f||dst[1500]!=0.125f)return 2;
    try{std::vector<float> empty;preserve_umxl_silence(src,empty);return 3;}catch(const std::invalid_argument&){}
    try{separate_umxl(std::vector<float>{0,0,0},L"missing.onnx");return 4;}catch(const std::invalid_argument&){}
    return 0;
}
