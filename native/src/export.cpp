#include "v2m.hpp"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <fstream>
#include <iomanip>
#include <limits>
#include <locale>
#include <stdexcept>

namespace v2m {
namespace {
using Bytes = std::vector<std::uint8_t>;
constexpr std::uint32_t ticks_per_beat = 480;

constexpr std::uint32_t max_delta = 0x0fffffff;

void append_be(Bytes& dst, std::uint32_t value, unsigned size) {
    while (size > 0)
        dst.push_back(static_cast<std::uint8_t>(value >> (8 * --size)));
}

void append_vlq(Bytes& dst, std::uint64_t value) {
    if (value > max_delta)
        throw std::runtime_error("MIDI delta exceeds its 28-bit limit");
    unsigned shift = 0;
    while ((value >> (shift + 7)) != 0)
        shift += 7;
    while (shift > 0) {
        dst.push_back(static_cast<std::uint8_t>(((value >> shift) & 0x7f) | 0x80));
        shift -= 7;
    }
    dst.push_back(static_cast<std::uint8_t>(value & 0x7f));
}

void validate_note(const Note& note) {
    if (!std::isfinite(note.start) || !std::isfinite(note.end) ||
        !std::isfinite(note.amplitude) || note.start < 0 || note.end < note.start ||
        note.pitch < 0 || note.pitch > 127)
        throw std::runtime_error("Invalid note timing, pitch or amplitude");
}

// Match Python round() for nonnegative times and velocities, including ties.
double round_even(double value) {
    const auto integral = std::floor(value);
    const auto frac = value - integral;
    return integral + (frac > .5 || (frac == .5 && std::fmod(integral, 2.) == 1.) ? 1. : 0.);
}

std::uint64_t to_ticks(double seconds, int bpm) {
    const auto ticks = round_even(seconds * (ticks_per_beat * bpm / 60.0));
    // Stay in the exactly representable integer domain of double, with room for +1.
    if (!std::isfinite(ticks) || ticks >= 9007199254740992.0)
        throw std::runtime_error("Note time exceeds the supported MIDI range");
    return static_cast<std::uint64_t>(ticks);
}

std::ofstream open_output(const std::filesystem::path& path) {
    std::ofstream stream;
    stream.exceptions(std::ios::failbit | std::ios::badbit);
    stream.open(path, std::ios::binary | std::ios::trunc);
    return stream;
}

void write_bytes(std::ofstream& stream, const Bytes& bytes) {
    stream.write(reinterpret_cast<const char*>(bytes.data()),
                 static_cast<std::streamsize>(bytes.size()));
}
} // namespace

void write_midi(const std::filesystem::path& file, const std::vector<Note>& notes, const Options& opts) {
    const int bpm=opts.bpm;
    struct Event {
        std::uint64_t tick;
        unsigned order; std::uint8_t status;
        std::uint8_t pitch, velocity;
    };
    std::vector<Event> events;
    if (notes.size() > events.max_size() / 2)
        throw std::runtime_error("Too many MIDI note events");
    events.reserve(notes.size() * 2);
    for (const auto& note : notes) {
        validate_note(note);
        const auto start = to_ticks(note.start, bpm);
        const auto finish = std::max(start + 1, to_ticks(note.end, bpm));
        const auto pitch = static_cast<std::uint8_t>(note.pitch);
        const auto velocity = static_cast<std::uint8_t>(
            std::max(1., round_even(std::clamp(note.amplitude, 0., 1.) * 127.)));
        events.push_back({start, 3, 0x90, pitch, velocity});
        events.push_back({finish, 0, 0x80, pitch, 0});
        if (opts.bend_range) {
            for (const auto& b : note.bends) {
                const auto tick = to_ticks(note.start+b.offset, bpm);
                if (tick >= finish) continue;
                int value = std::clamp(b.value + 8192, 0, 16383);
                events.push_back({tick, 2, 0xe0, static_cast<std::uint8_t>(value & 127), static_cast<std::uint8_t>(value >> 7)});
            }
            events.push_back({finish, 1, 0xe0, 0, 64});
        }
    }
    std::stable_sort(events.begin(), events.end(), [](const Event& lhs, const Event& rhs) {
        return lhs.tick != rhs.tick ? lhs.tick < rhs.tick : lhs.order < rhs.order;
    });

    Bytes track{0, 0xff, 0x03, 6, 'v', 'o', 'c', 'a', 'l', 's', 0, 0xff, 0x51, 3};
    append_be(track, 60'000'000 / bpm, 3);
    // Keep the Python default vocal program (zero-based MIDI program 53).
    track.insert(track.end(), {0, 0xc0, 53});
    if (opts.bend_range)
        track.insert(track.end(), {0,0xb0,101,0,0,0xb0,100,0,0,0xb0,6,static_cast<std::uint8_t>(opts.bend_range),
                                   0,0xb0,38,0,0,0xb0,101,127,0,0xb0,100,127});
    std::uint64_t previous = 0;
    for (const auto& event : events) {
        append_vlq(track, event.tick - previous);
        track.push_back(event.status);
        track.push_back(event.pitch);
        track.push_back(event.velocity);
        previous = event.tick;
    }
    track.insert(track.end(), {0, 0xff, 0x2f, 0});
    if (track.size() > std::numeric_limits<std::uint32_t>::max() ||
        track.size() > static_cast<std::uintmax_t>(std::numeric_limits<std::streamsize>::max()))
        throw std::runtime_error("MIDI track exceeds the supported chunk size");

    Bytes header{'M', 'T', 'h', 'd', 0, 0, 0, 6, 0, 1, 0, 1};
    append_be(header, ticks_per_beat, 2);
    header.insert(header.end(), {'M', 'T', 'r', 'k'});
    append_be(header, static_cast<std::uint32_t>(track.size()), 4);
    auto stream = open_output(file);
    write_bytes(stream, header);
    write_bytes(stream, track);
    stream.close();
}

void write_csv(const std::filesystem::path& file, const std::vector<Note>& notes) {
    for (const auto& note : notes)
        validate_note(note);
    auto stream = open_output(file);
    stream.imbue(std::locale::classic());
    stream << "\xef\xbb\xbf" "start_s,end_s,dur_s,pitch_midi,amplitude,bend_start\r\n"
           << std::fixed << std::setprecision(3);
    for (const auto& note : notes) {
        stream << note.start << ',' << note.end << ',' << note.end - note.start << ','
               << note.pitch << ',' << note.amplitude << ',';
        if (note.bends.empty()) stream << "0.0";
        else stream << note.bends.front().value;
        stream << "\r\n";
    }
    stream.close();
}
} // namespace v2m
