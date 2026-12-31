#pragma once
#include <cstddef>
#include <filesystem>
#include <string>
#include <vector>

namespace v2m {
std::string ort_provider_report();
// Conservative pre-allocation limit for full-track UMX-L. Never truncate input.
std::size_t umxl_max_frames();
int umxl_default_threads();
// CPU-only UMX-L separation; 0 threads selects <=16 host threads.
std::vector<float> separate_umxl(std::vector<float> planar_stereo,
    const std::filesystem::path& model,int threads=0);
void preserve_umxl_silence(const std::vector<float>& input,std::vector<float>& output);
}
