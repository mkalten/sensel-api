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
project(sensel VERSION 0.8.3 LANGUAGES C)

include(GNUInstallDirs)

set(SENSEL_SOURCES
    src/sensel.c
    src/sensel_register.c)

if(WIN32)
    list(APPEND SENSEL_SOURCES src/sensel_serial_win.c)
else()
    # POSIX serial layer; used on macOS and Linux.
    list(APPEND SENSEL_SOURCES src/sensel_serial_linux.c)
endif()

add_library(sensel ${SENSEL_SOURCES})
add_library(sensel::sensel ALIAS sensel)

target_include_directories(sensel PUBLIC
    $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/src>
    $<INSTALL_INTERFACE:${CMAKE_INSTALL_INCLUDEDIR}>)
set_target_properties(sensel PROPERTIES C_STANDARD 99 POSITION_INDEPENDENT_CODE ON)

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

# Install rules: mirror the original installer layout (library in lib,
# public headers flat in include).
install(TARGETS sensel EXPORT SenselTargets
    RUNTIME DESTINATION ${CMAKE_INSTALL_BINDIR}
    LIBRARY DESTINATION ${CMAKE_INSTALL_LIBDIR}
    ARCHIVE DESTINATION ${CMAKE_INSTALL_LIBDIR})

install(FILES
    src/sensel.h
    src/sensel_types.h
    src/sensel_device.h
    src/sensel_protocol.h
    DESTINATION ${CMAKE_INSTALL_INCLUDEDIR})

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
