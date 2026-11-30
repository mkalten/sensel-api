# Canonical cross-platform CMake build for the core (MIT) LibSensel.
#
# Produces the same library artifacts as the original platform-specific
# build systems:
#   Windows: LibSensel.dll / LibSensel.lib
#   macOS:   libSensel.dylib  (install name /usr/local/lib/libSensel.dylib)
#   Linux:   libsensel.so     (soname libsensel.so)
#
# Shared or static linkage is controlled by the standard BUILD_SHARED_LIBS
# option (static when unset/off).
cmake_minimum_required(VERSION 3.16)
project(sensel VERSION 0.9.0 LANGUAGES C)

include(GNUInstallDirs)

# Build with force-frame decompression support. When ON, the open
# decompressor (sensel_decompress.c, MIT-licensed independent reimplementation)
# is built as libSenselDecompress — a drop-in replacement for Sensel's
# closed-source binary — and libSensel is compiled with SENSEL_PRESSURE and
# linked against it, mirroring the original two-library structure exactly.
# When OFF, libSensel is built without pressure/labels support (upstream's
# default Makefile behavior) and libSenselDecompress is not built.
option(SENSEL_ENABLE_PRESSURE "Build force-frame decompression support" ON)


set(SENSEL_SOURCES
    src/sensel.c
    src/sensel_register.c)

if(WIN32)
    list(APPEND SENSEL_SOURCES src/sensel_serial_win.c)
elseif(APPLE)
    # macOS backend: IOKit vendor-ID discovery, cu.*-only enumeration, TIOCEXCL.
    list(APPEND SENSEL_SOURCES src/sensel_serial_mac.c)
else()
    # POSIX serial layer (Linux).
    list(APPEND SENSEL_SOURCES src/sensel_serial_linux.c)
endif()

add_library(sensel ${SENSEL_SOURCES})
add_library(sensel::sensel ALIAS sensel)

target_include_directories(sensel PUBLIC
    $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/src>
    $<INSTALL_INTERFACE:${CMAKE_INSTALL_INCLUDEDIR}>)
set_target_properties(sensel PROPERTIES C_STANDARD 99 POSITION_INDEPENDENT_CODE ON)

if(APPLE)
    target_link_libraries(sensel PRIVATE "-framework IOKit" "-framework CoreFoundation")
endif()

# Symbol export bookkeeping. On non-Windows platforms SENSEL_API is a
# visibility attribute regardless of linkage; on Windows static consumers
# must see neither dllimport nor dllexport.
target_compile_definitions(sensel PRIVATE SENSEL_EXPORTS)
if(WIN32)
    if(NOT BUILD_SHARED_LIBS)
        target_compile_definitions(sensel PUBLIC SENSEL_STATIC_DEFINE)
    endif()
else()
    target_compile_options(sensel PRIVATE -fvisibility=hidden -O2 -Wall)
endif()

if(WIN32)
    set_target_properties(sensel PROPERTIES OUTPUT_NAME LibSensel)
    target_link_libraries(sensel PRIVATE setupapi advapi32)
elseif(APPLE)
    # Match the original binary exactly: compatibility/current version 1.0.0
    # and the absolute install name /usr/local/lib/libSensel.dylib (with the
    # default prefix). The install_name is wired through the linker flag so
    # it applies in the build tree as well as after installation.
    set_target_properties(sensel PROPERTIES
        OUTPUT_NAME Sensel
        MACHO_COMPATIBILITY_VERSION 1.0.0
        MACHO_CURRENT_VERSION 1.0.0)
    if(BUILD_SHARED_LIBS)
        target_link_options(sensel PRIVATE
            "-Wl,-install_name,${CMAKE_INSTALL_FULL_LIBDIR}/libSensel.dylib")
    endif()
else()
    # Match the original Linux Makefile: plain unversioned soname libsensel.so
    set_target_properties(sensel PROPERTIES OUTPUT_NAME sensel)
    if(BUILD_SHARED_LIBS)
        target_link_options(sensel PRIVATE "-Wl,-soname,libsensel.so")
    endif()
endif()

if(SENSEL_ENABLE_PRESSURE)
    add_library(senseldecompress src/sensel_decompress.c)
    add_library(sensel::senseldecompress ALIAS senseldecompress)
    target_include_directories(senseldecompress PUBLIC
        $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/src>
        $<INSTALL_INTERFACE:${CMAKE_INSTALL_INCLUDEDIR}>)
    set_target_properties(senseldecompress PROPERTIES C_STANDARD 99 POSITION_INDEPENDENT_CODE ON)
    target_compile_definitions(senseldecompress PRIVATE SENSEL_EXPORTS)
    if(WIN32)
        if(NOT BUILD_SHARED_LIBS)
            target_compile_definitions(senseldecompress PUBLIC SENSEL_STATIC_DEFINE)
        endif()
    else()
        target_compile_options(senseldecompress PRIVATE -fvisibility=hidden -O2 -Wall -ffp-contract=off)
    endif()

    if(WIN32)
        set_target_properties(senseldecompress PROPERTIES OUTPUT_NAME LibSenselDecompress)
    elseif(APPLE)
        set_target_properties(senseldecompress PROPERTIES
            OUTPUT_NAME SenselDecompress
            MACHO_COMPATIBILITY_VERSION 1.0.0
            MACHO_CURRENT_VERSION 1.0.0)
        if(BUILD_SHARED_LIBS)
            target_link_options(senseldecompress PRIVATE
                "-Wl,-install_name,${CMAKE_INSTALL_FULL_LIBDIR}/libSenselDecompress.dylib")
        endif()
    else()
        set_target_properties(senseldecompress PROPERTIES OUTPUT_NAME senseldecompress)
        if(BUILD_SHARED_LIBS)
            target_link_options(senseldecompress PRIVATE "-Wl,-soname,libsenseldecompress.so")
        endif()
    endif()

    # libSensel carries the SENSEL_PRESSURE code paths and depends on
    # libSenselDecompress, exactly like the original binaries.
    target_compile_definitions(sensel PRIVATE SENSEL_PRESSURE)
    target_link_libraries(sensel PRIVATE senseldecompress)
endif()

# Install rules: mirror the original installer layout (library in lib,
# public headers flat in include).
if(SENSEL_ENABLE_PRESSURE)
    set(SENSEL_INSTALL_TARGETS sensel senseldecompress)
else()
    set(SENSEL_INSTALL_TARGETS sensel)
endif()

install(TARGETS ${SENSEL_INSTALL_TARGETS} EXPORT SenselTargets
    RUNTIME DESTINATION ${CMAKE_INSTALL_BINDIR}
    LIBRARY DESTINATION ${CMAKE_INSTALL_LIBDIR}
    ARCHIVE DESTINATION ${CMAKE_INSTALL_LIBDIR})

set(SENSEL_PUBLIC_HEADERS
    src/sensel.h
    src/sensel_types.h
    src/sensel_device.h
    src/sensel_protocol.h)
if(SENSEL_ENABLE_PRESSURE)
    list(APPEND SENSEL_PUBLIC_HEADERS src/sensel_decompress.h)
endif()
install(FILES ${SENSEL_PUBLIC_HEADERS} DESTINATION ${CMAKE_INSTALL_INCLUDEDIR})

install(EXPORT SenselTargets
    NAMESPACE sensel::
    DESTINATION ${CMAKE_INSTALL_LIBDIR}/cmake/Sensel)

include(CMakePackageConfigHelpers)
configure_package_config_file(
    ${CMAKE_CURRENT_SOURCE_DIR}/../cmake/SenselConfig.cmake.in
    ${CMAKE_CURRENT_BINARY_DIR}/SenselConfig.cmake
    INSTALL_DESTINATION ${CMAKE_INSTALL_LIBDIR}/cmake/Sensel)
write_basic_package_version_file(
    ${CMAKE_CURRENT_BINARY_DIR}/SenselConfigVersion.cmake
    VERSION ${PROJECT_VERSION}
    COMPATIBILITY SameMajorVersion)
install(FILES
    ${CMAKE_CURRENT_BINARY_DIR}/SenselConfig.cmake
    ${CMAKE_CURRENT_BINARY_DIR}/SenselConfigVersion.cmake
    DESTINATION ${CMAKE_INSTALL_LIBDIR}/cmake/Sensel)
