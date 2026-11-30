cmake_minimum_required(VERSION 3.16)
project(sensel_api VERSION 0.9.0 LANGUAGES C)

include(CTest)

add_subdirectory(sensel-lib)

include(GNUInstallDirs)
add_subdirectory(sensel-tools)

if(BUILD_TESTING)
    add_subdirectory(sensel-test)
    add_subdirectory(sensel-examples/sensel-c)
endif()
