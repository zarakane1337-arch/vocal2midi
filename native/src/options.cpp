#include "v2m.hpp"
#include <algorithm>
#include <cmath>
namespace v2m {
void postprocess(std::vector<Note>& notes, const std::vector<Frame>& frames, const Options& o) {
    constexpr double hop=.016;
    const double grid=o.grid ? (60. / o.bpm) * 4 / o.grid : 0;
    double previous=0;
    auto out=notes.begin();
    for(auto it=notes.begin(); it!=notes.end(); ++it) {
        Note n=std::move(*it);
        const int key=n.pitch+o.transpose;
        if(key<0 || key>127) continue;
        const double before=n.start, length=n.end-before;
        if(grid){
            n.start=std::max(previous, std::nearbyint(before/grid)*grid);
            n.end=std::max(n.start+60./(480*o.bpm), std::nearbyint(n.end/grid)*grid);
        }
        if(o.bend_range && length>0){
            const auto first=static_cast<size_t>(std::llround(before/hop));
            const auto end=std::min(frames.size(), static_cast<size_t>(std::llround((before+length)/hop)));
            for(auto i=first;i<end;++i){
                const auto hz=frames[i].hz;
                if(!(hz>0) || !std::isfinite(hz) || frames[i].confidence<o.confidence || hz<o.fmin || hz>o.fmax) continue;
                const double d=69+12*std::log2(hz/440.)-n.pitch;
                const int b=static_cast<int>(std::nearbyint(std::clamp(d*8192/o.bend_range,-8192.,8191.)));
                if(n.bends.empty()||n.bends.back().value!=b)
                    n.bends.push_back({std::max(0.,i*hop-before)*(n.end-n.start)/length,b});
            }
        }
        n.amplitude=o.velocity_floor+n.amplitude*(1-o.velocity_floor);
        n.pitch=key; previous=n.end;
        *out++=std::move(n);
    }
    notes.erase(out,notes.end());
}
}
