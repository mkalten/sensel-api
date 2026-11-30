# Test suite for libSensel and its wrappers.
#
# Offline tests must pass everywhere. Hardware tests exit with code 77 when
# no Sensel device is present and are reported as skipped by CTest. The
# frame-loss regression is covered by the hardware tests (the counter logic
# itself is inlined in sensel.c).

set(SENSEL_LIB_SRC ${CMAKE_SOURCE_DIR}/sensel-lib/src)

# --- Offline library tests ---

if(NOT WIN32)
    # Probe/scan logic against a pty-backed fake device. Links the serial and
    # register internals directly because they are not part of the public ABI.
    add_executable(test_serial_probe
        lib/test_serial_probe.c
        ${SENSEL_LIB_SRC}/sensel_serial_linux.c
        ${SENSEL_LIB_SRC}/sensel_register.c)
    target_include_directories(test_serial_probe PRIVATE ${SENSEL_LIB_SRC})
    set_target_properties(test_serial_probe PROPERTIES C_STANDARD 99)
    if(APPLE)
        target_link_libraries(test_serial_probe PRIVATE util)
    endif()
    add_test(NAME serial_probe COMMAND test_serial_probe)
endif()

# Decompressor golden regression: synthetic frames decoded and compared
# against hashes verified bit-exact with the original closed-source
# libSenselDecompress binary, plus malformed-input and metadata validation.
add_executable(test_decompress
    lib/test_decompress.c
    ${SENSEL_LIB_SRC}/sensel_decompress.c)
target_include_directories(test_decompress PRIVATE ${SENSEL_LIB_SRC} lib)
target_compile_definitions(test_decompress PRIVATE SENSEL_STATIC_DEFINE)
set_target_properties(test_decompress PROPERTIES C_STANDARD 99)
if(NOT WIN32)
    target_compile_options(test_decompress PRIVATE -ffp-contract=off)
endif()
add_test(NAME decompress COMMAND test_decompress)

# --- Hardware tests (skipped automatically when no device is present) ---

# Hardware tests link an internal static build of the library rather than the
# shared target: the shared library's install name is the absolute path
# /usr/local/lib/libSensel.dylib (upstream artifact parity), so executables
# linked against the build-tree dylib would silently load any installed copy
# at runtime instead of the code under test.
if(WIN32)
    set(SENSEL_SERIAL_SRC ${SENSEL_LIB_SRC}/sensel_serial_win.c)
elseif(APPLE)
    set(SENSEL_SERIAL_SRC ${SENSEL_LIB_SRC}/sensel_serial_mac.c)
else()
    set(SENSEL_SERIAL_SRC ${SENSEL_LIB_SRC}/sensel_serial_linux.c)
endif()

add_library(sensel_teststatic STATIC
    ${SENSEL_LIB_SRC}/sensel.c
    ${SENSEL_LIB_SRC}/sensel_register.c
    ${SENSEL_LIB_SRC}/sensel_decompress.c
    ${SENSEL_SERIAL_SRC})
target_include_directories(sensel_teststatic PUBLIC ${SENSEL_LIB_SRC})
target_compile_definitions(sensel_teststatic PUBLIC SENSEL_STATIC_DEFINE)
target_compile_definitions(sensel_teststatic PRIVATE SENSEL_EXPORTS SENSEL_PRESSURE)
if(NOT WIN32)
    target_compile_options(sensel_teststatic PRIVATE -ffp-contract=off)
endif()
set_target_properties(sensel_teststatic PROPERTIES C_STANDARD 99)
if(WIN32)
    target_link_libraries(sensel_teststatic PRIVATE setupapi advapi32)
elseif(APPLE)
    target_link_libraries(sensel_teststatic PRIVATE "-framework IOKit" "-framework CoreFoundation")
endif()

foreach(hwtest scan open_contacts pressure open_variants getset accel contacts stress)
    add_executable(test_hw_${hwtest} hardware/test_hw_${hwtest}.c)
    target_link_libraries(test_hw_${hwtest} PRIVATE sensel_teststatic)
    set_target_properties(test_hw_${hwtest} PROPERTIES C_STANDARD 99)
    add_test(NAME hw_${hwtest} COMMAND test_hw_${hwtest})
    set_tests_properties(hw_${hwtest} PROPERTIES SKIP_RETURN_CODE 77)
endforeach()

# Wedged-streaming-device recovery regression. wedge_util leaves the device
# streaming on purpose; the test verifies scan+open recover it.
add_executable(wedge_util hardware/wedge_util.c)
target_link_libraries(wedge_util PRIVATE sensel_teststatic)
set_target_properties(wedge_util PROPERTIES C_STANDARD 99)

add_executable(test_hw_wedged_recovery hardware/test_hw_wedged_recovery.c)
target_link_libraries(test_hw_wedged_recovery PRIVATE sensel_teststatic)
target_compile_definitions(test_hw_wedged_recovery PRIVATE
    WEDGE_UTIL_PATH="$<TARGET_FILE:wedge_util>")
set_target_properties(test_hw_wedged_recovery PROPERTIES C_STANDARD 99)
add_test(NAME hw_wedged_recovery COMMAND test_hw_wedged_recovery)
set_tests_properties(hw_wedged_recovery PROPERTIES SKIP_RETURN_CODE 77 TIMEOUT 60)

# API misuse / error paths — no device needed. Must fail gracefully, never crash.
add_executable(test_api_misuse lib/test_api_misuse.c)
target_link_libraries(test_api_misuse PRIVATE sensel_teststatic)
set_target_properties(test_api_misuse PROPERTIES C_STANDARD 99)
add_test(NAME api_misuse COMMAND test_api_misuse)

# Register-aware fake device end-to-end test: full open path, register
# round-trips, and wedged-streaming-device recovery — all offline.
if(NOT WIN32)
    add_executable(test_offline_device lib/test_offline_device.c)
    target_link_libraries(test_offline_device PRIVATE sensel_teststatic)
    target_include_directories(test_offline_device PRIVATE lib)
    set_target_properties(test_offline_device PROPERTIES C_STANDARD 99)
    if(APPLE)
        target_link_libraries(test_offline_device PRIVATE util)
    endif()
    add_test(NAME offline_device COMMAND test_offline_device)
    set_tests_properties(offline_device PROPERTIES TIMEOUT 60)

    add_executable(test_chunked_read lib/test_chunked_read.c)
    target_link_libraries(test_chunked_read PRIVATE sensel_teststatic)
    target_include_directories(test_chunked_read PRIVATE lib ${SENSEL_LIB_SRC})
    set_target_properties(test_chunked_read PROPERTIES C_STANDARD 99)
    if(APPLE)
        target_link_libraries(test_chunked_read PRIVATE util)
    endif()
    add_test(NAME chunked_read COMMAND test_chunked_read)
    set_tests_properties(chunked_read PROPERTIES TIMEOUT 60)

    add_executable(test_fullflash lib/test_fullflash.c)
    target_link_libraries(test_fullflash PRIVATE sensel_teststatic)
    target_include_directories(test_fullflash PRIVATE lib ${SENSEL_LIB_SRC})
    set_target_properties(test_fullflash PROPERTIES C_STANDARD 99)
    if(APPLE)
        target_link_libraries(test_fullflash PRIVATE util)
    endif()
    add_test(NAME fullflash COMMAND test_fullflash)
    set_tests_properties(fullflash PROPERTIES TIMEOUT 120)

    find_package(Python3 COMPONENTS Interpreter)
    if(Python3_Interpreter_FOUND)
        add_test(NAME carve_flash COMMAND ${Python3_EXECUTABLE}
                 ${CMAKE_SOURCE_DIR}/sensel-test/scripts/test_carve_flash.py)
        set_tests_properties(carve_flash PROPERTIES TIMEOUT 60)
    endif()
endif()

# Python wrapper tests — offline marshalling plus hardware smoke. The wrapper
# loads the installed /usr/local/lib/libSensel.dylib, exercising the library
# exactly as end users' applications do.
find_package(Python3 COMPONENTS Interpreter)
if(Python3_Interpreter_FOUND)
    add_test(NAME python_wrapper COMMAND ${Python3_EXECUTABLE}
        ${CMAKE_CURRENT_SOURCE_DIR}/python/test_wrapper.py)
    add_test(NAME python_hw COMMAND ${Python3_EXECUTABLE}
        ${CMAKE_CURRENT_SOURCE_DIR}/python/test_hw_python.py)
    set_tests_properties(python_hw PROPERTIES SKIP_RETURN_CODE 77 TIMEOUT 60)
endif()
