cmake_minimum_required(VERSION 3.21)
project(vocal2midi_native LANGUAGES CXX)
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
if(NOT WIN32 OR NOT CMAKE_SIZEOF_VOID_P EQUAL 8)
  message(FATAL_ERROR "This prototype currently targets Windows x64")
endif()
add_executable(vocal2midi_native src/main.cpp src/pitch.cpp src/wav.cpp
               src/segment.cpp src/export.cpp src/options.cpp src/umxl.cpp)
add_library(v2m_demucs STATIC src/demucs.cpp src/spectrum.cpp src/split.cpp)
target_include_directories(v2m_demucs PUBLIC src)
target_link_libraries(vocal2midi_native PRIVATE v2m_demucs)
if(MINGW)
  target_link_options(vocal2midi_native PRIVATE -municode -static)
endif()
if(MSVC)
  target_compile_options(vocal2midi_native PRIVATE /utf-8 /W4)
  target_compile_options(v2m_demucs PRIVATE /utf-8 /W4)
else()
  target_compile_options(vocal2midi_native PRIVATE -Wall -Wextra)
  target_compile_options(v2m_demucs PRIVATE -Wall -Wextra)
endif()
include(cmake/Ort.cmake)
target_include_directories(v2m_demucs SYSTEM PRIVATE "${_ort_include}")
set(SWIFTF0_MODEL "${CMAKE_CURRENT_SOURCE_DIR}/../.venv/Lib/site-packages/swift_f0/model.onnx"
    CACHE FILEPATH "SwiftF0 model for tests")
set(UMXL_MODEL "" CACHE FILEPATH "Optional local UMX-L ONNX model for tests")
option(V2M_ENABLE_PYTHON_TESTS
  "Register optional Python/FFmpeg-assisted tests (never enabled by default)" OFF)
include(CTest)
if(BUILD_TESTING)
  add_executable(umxl_checks tests/umxl_checks.cpp src/umxl.cpp)
  target_include_directories(umxl_checks PRIVATE src)
  target_include_directories(umxl_checks SYSTEM PRIVATE "${_ort_include}")
  if(MINGW)
    target_link_options(umxl_checks PRIVATE -static)
  endif()
  add_test(NAME umxl_checks COMMAND umxl_checks)
  add_test(NAME provider_report COMMAND vocal2midi_native --providers)
  # The probe requires a user-supplied SwiftF0 model.  Do not make a missing
  # model (or a developer .venv) turn the default native CTest into a failure.
  if(EXISTS "${SWIFTF0_MODEL}")
    add_test(NAME silent_inference COMMAND vocal2midi_native --probe "${SWIFTF0_MODEL}")
  else()
    message(STATUS "SwiftF0 model not found; silent_inference is available after setting SWIFTF0_MODEL")
  endif()
  add_executable(segment_checks tests/segment_checks.cpp src/segment.cpp)
  target_include_directories(segment_checks PRIVATE src)
  add_test(NAME segment_checks COMMAND segment_checks)
  add_executable(pcm_checks tests/pcm_checks.cpp src/wav.cpp)
  target_include_directories(pcm_checks PRIVATE src)
  add_test(NAME pcm_checks COMMAND pcm_checks "${CMAKE_CURRENT_BINARY_DIR}/pcm-check.wav")
  add_executable(split_checks tests/split_checks.cpp)
  target_link_libraries(split_checks PRIVATE v2m_demucs)
  add_test(NAME split_checks COMMAND split_checks)
  # The numerical regression probe expects the runtime DLL copied by the CLI target.
  add_executable(demucs_probe tests/demucs_probe.cpp)
  target_link_libraries(demucs_probe PRIVATE v2m_demucs)
  add_dependencies(demucs_probe vocal2midi_native)
  if(MINGW)
    target_link_options(pcm_checks PRIVATE -static)
    target_link_options(split_checks PRIVATE -static)
    target_link_options(demucs_probe PRIVATE -municode -static)
  endif()
  if(V2M_ENABLE_PYTHON_TESTS)
    find_package(Python3 COMPONENTS Interpreter REQUIRED)
    if(UMXL_MODEL)
      add_test(NAME umxl_cli COMMAND "${Python3_EXECUTABLE}"
         "${CMAKE_CURRENT_SOURCE_DIR}/tests/umxl_cli.py"
         "$<TARGET_FILE:vocal2midi_native>" "${UMXL_MODEL}" "${SWIFTF0_MODEL}")
      set_tests_properties(umxl_cli PROPERTIES LABELS python)
    endif()
    add_test(NAME cli_checks COMMAND "${Python3_EXECUTABLE}"
        "${CMAKE_CURRENT_SOURCE_DIR}/tests/cli_checks.py"
        "$<TARGET_FILE:vocal2midi_native>" "${SWIFTF0_MODEL}")
    set_tests_properties(cli_checks PROPERTIES LABELS python)
    add_test(NAME pcm_soundfile COMMAND "${Python3_EXECUTABLE}"
        "${CMAKE_CURRENT_SOURCE_DIR}/tests/pcm_soundfile.py" "$<TARGET_FILE:pcm_checks>")
    set_tests_properties(pcm_soundfile PROPERTIES SKIP_RETURN_CODE 77 LABELS python)
  endif()
endif()

if(BUILD_TESTING)
  add_executable(options_checks tests/options_checks.cpp src/options.cpp src/segment.cpp)
  target_include_directories(options_checks PRIVATE src)
  if(MINGW)
    target_link_options(options_checks PRIVATE -static)
  endif()
  add_test(NAME options_checks COMMAND options_checks)
endif()

option(V2M_BUILD_DESKTOP "Build the native Qt 6 desktop" OFF)
if(V2M_BUILD_DESKTOP)
  # Prefer a project-local SDK when the caller did not provide Qt6_DIR or a
  # CMAKE_PREFIX_PATH. This keeps source builds reproducible without assuming
  # a machine-wide Qt installation or reinstalling any Python package.
  if(NOT Qt6_DIR OR Qt6_DIR MATCHES "-NOTFOUND$")
    set(_v2m_qt_candidates
      "${CMAKE_CURRENT_SOURCE_DIR}/../.cache/native-qt-dev/ucrt64/lib/cmake/Qt6"
      "${CMAKE_CURRENT_SOURCE_DIR}/../.cache/native-qt-dev/mingw64/lib/cmake/Qt6")
    foreach(_v2m_qt_candidate IN LISTS _v2m_qt_candidates)
      if(EXISTS "${_v2m_qt_candidate}/Qt6Config.cmake")
        set(Qt6_DIR "${_v2m_qt_candidate}" CACHE PATH "Project-local Qt6 package directory" FORCE)
        break()
      endif()
    endforeach()
  endif()
  find_package(Qt6 6.4 REQUIRED COMPONENTS Widgets)
  add_executable(VOCAL2MIDI WIN32 gui/main.cpp gui/runner.cpp)
  target_link_libraries(VOCAL2MIDI PRIVATE Qt6::Widgets)
  if(TARGET Qt6::EntryPoint)
    target_link_libraries(VOCAL2MIDI PRIVATE Qt6::EntryPoint)
  endif()
  if(MSVC)
    target_compile_options(VOCAL2MIDI PRIVATE /utf-8)
  endif()
  add_dependencies(VOCAL2MIDI vocal2midi_native)

  # A CMake build tree is also used by the desktop CTest entries below.  Keep
  # it runnable without requiring the user to unpack a separate release
  # bundle: deploy the Qt runtime and platform plugins beside VOCAL2MIDI.exe
  # after every build.  The release packagers still produce their own
  # allow-listed payload; this is only a developer/test convenience.
  find_program(V2M_WINDEPLOYQT
    NAMES windeployqt-qt6 windeployqt windeployqt6
    HINTS "${QT_HOST_BINS}" "${QT6_INSTALL_PREFIX}/bin")
  if(V2M_WINDEPLOYQT)
    add_custom_command(TARGET VOCAL2MIDI POST_BUILD
      COMMAND "${V2M_WINDEPLOYQT}" --no-translations
              "$<TARGET_FILE:VOCAL2MIDI>"
      COMMENT "Deploying Qt runtime for the native desktop build"
      VERBATIM)
  else()
    message(WARNING "windeployqt was not found; desktop build will need Qt DLLs on PATH")
  endif()

  # The MSYS2/UCRT Qt package keeps ICU, Brotli, FreeType and similar runtime
  # DLLs in the same bin directory as Qt6*.dll.  windeployqt does not always
  # copy these transitive dependencies (for example libicuin78.dll), so copy
  # the package's DLL set beside the executable as a developer build runtime.
  # This is deliberately limited to *.dll; no Qt tools or other executables
  # are copied into the build tree.
  file(GLOB V2M_QT_RUNTIME_DLLS "${QT6_INSTALL_PREFIX}/bin/*.dll")
  foreach(V2M_QT_RUNTIME_DLL IN LISTS V2M_QT_RUNTIME_DLLS)
    add_custom_command(TARGET VOCAL2MIDI POST_BUILD
      COMMAND "${CMAKE_COMMAND}" -E copy_if_different
              "${V2M_QT_RUNTIME_DLL}"
              "$<TARGET_FILE_DIR:VOCAL2MIDI>"
      VERBATIM)
  endforeach()

  # windeployqt only copies plugins it detects as needed by the executable.
  # The tests intentionally use the offscreen platform, so make that plugin
  # explicit as well.  Qt's package layout differs between MSYS2 and the
  # official SDK, hence both common plugin roots are searched.
  find_file(V2M_QWINDOWS_PLUGIN qwindows.dll
    PATHS "${QT6_INSTALL_PREFIX}/plugins/platforms"
          "${QT6_INSTALL_PREFIX}/share/qt6/plugins/platforms"
    NO_DEFAULT_PATH)
  find_file(V2M_QOFFSCREEN_PLUGIN qoffscreen.dll
    PATHS "${QT6_INSTALL_PREFIX}/plugins/platforms"
          "${QT6_INSTALL_PREFIX}/share/qt6/plugins/platforms"
    NO_DEFAULT_PATH)
  foreach(V2M_PLATFORM_PLUGIN IN ITEMS V2M_QWINDOWS_PLUGIN V2M_QOFFSCREEN_PLUGIN)
    if(${V2M_PLATFORM_PLUGIN})
      add_custom_command(TARGET VOCAL2MIDI POST_BUILD
        COMMAND "${CMAKE_COMMAND}" -E make_directory
                "$<TARGET_FILE_DIR:VOCAL2MIDI>/plugins/platforms"
        COMMAND "${CMAKE_COMMAND}" -E copy_if_different
                "${${V2M_PLATFORM_PLUGIN}}"
                "$<TARGET_FILE_DIR:VOCAL2MIDI>/plugins/platforms"
        VERBATIM)
    endif()
  endforeach()
  file(GENERATE
    OUTPUT "$<TARGET_FILE_DIR:VOCAL2MIDI>/qt.conf"
    CONTENT "[Paths]\nPlugins=plugins\n")

  if(BUILD_TESTING)
    add_test(NAME desktop_smoke COMMAND VOCAL2MIDI --ui-smoke -platform offscreen)
    add_test(NAME desktop_queue COMMAND VOCAL2MIDI --queue-smoke -platform offscreen)
    add_executable(desktop_window_checks tests/desktop_window.cpp gui/runner.cpp)
    target_link_libraries(desktop_window_checks PRIVATE Qt6::Widgets)
    # Build the GUI first so its post-build Qt deployment also prepares this
    # target's shared output directory when the check is built directly.
    add_dependencies(desktop_window_checks vocal2midi_native VOCAL2MIDI)
    if(MSVC)
      target_compile_options(desktop_window_checks PRIVATE /utf-8)
    endif()
    find_program(V2M_FFMPEG NAMES ffmpeg)
    if(V2M_ENABLE_PYTHON_TESTS AND V2M_FFMPEG)
      add_test(NAME desktop_decode_cancel COMMAND "${Python3_EXECUTABLE}"
          "${CMAKE_CURRENT_SOURCE_DIR}/tests/desktop_decode.py"
          "$<TARGET_FILE:VOCAL2MIDI>" "${V2M_FFMPEG}" "${SWIFTF0_MODEL}" "$<TARGET_FILE:desktop_window_checks>")
      set_tests_properties(desktop_decode_cancel PROPERTIES LABELS python)
      if(UMXL_MODEL)
        add_test(NAME desktop_umxl COMMAND "${Python3_EXECUTABLE}"
          "${CMAKE_CURRENT_SOURCE_DIR}/tests/desktop_umxl.py"
          "$<TARGET_FILE:VOCAL2MIDI>" "${V2M_FFMPEG}" "${SWIFTF0_MODEL}" "${UMXL_MODEL}" "$<TARGET_FILE:desktop_window_checks>")
        set_tests_properties(desktop_umxl PROPERTIES LABELS python)
      endif()
    endif()
  endif()
endif()
