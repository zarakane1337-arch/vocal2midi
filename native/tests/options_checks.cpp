#include "v2m.hpp"
#include <cmath>
#include <iostream>
int main(){
    using namespace v2m;
    std::vector<Frame> f(20,{440,1,-14});
    std::vector<Note> n{{.016,.144,69,.75}};
    auto untouched=n; postprocess(untouched,f,{});
    if(untouched[0].start!=n[0].start || untouched[0].end!=n[0].end || untouched[0].pitch!=69 ||
       !untouched[0].bends.empty() || untouched[0].amplitude!=.75) return 1;
    Options o;o.transpose=3;o.grid=16;o.bend_range=2;o.velocity_floor=.2;
    f[2].hz=450;postprocess(n,f,o);
    if(n.size()!=1 || n[0].start!=0 || n[0].end!=.125 || n[0].pitch!=72 ||
       std::abs(n[0].amplitude-.8)>1e-9 || n[0].bends.size()<2 || n[0].bends[1].value<=0)return 2;
    for(const auto& b:n[0].bends)if(b.offset<0||b.offset>=.125)return 3;
    n={{0,1,126,1}};postprocess(n,f,o);if(!n.empty())return 4;
    o={};o.min_seconds=.8;
    if(!segment(std::vector<Frame>(20,{440,1,-14}),o).empty())return 5;
    return 0;
}
