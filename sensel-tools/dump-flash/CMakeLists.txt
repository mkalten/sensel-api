# Builds the sensel-dump-flash command-line tool. Like the hardware tests it
# compiles the library sources directly, because the chunked read primitive
# is library-internal and must not become public API.
set(SENSEL_LIB_SRC ${CMAKE_SOURCE_DIR}/sensel-lib/src)

if(WIN32)
    set(SENSEL_SERIAL_SRC ${SENSEL_LIB_SRC}/sensel_serial_win.c)
elseif(APPLE)
    set(SENSEL_SERIAL_SRC ${SENSEL_LIB_SRC}/sensel_serial_mac.c)
else()
    set(SENSEL_SERIAL_SRC ${SENSEL_LIB_SRC}/sensel_serial_linux.c)
endif()

add_executable(sensel-dump-flash
    src/main.c
    ${SENSEL_LIB_SRC}/sensel.c
    ${SENSEL_LIB_SRC}/sensel_register.c
    ${SENSEL_LIB_SRC}/sensel_decompress.c
    ${SENSEL_SERIAL_SRC})
target_include_directories(sensel-dump-flash PRIVATE ${SENSEL_LIB_SRC})
target_compile_definitions(sensel-dump-flash PUBLIC SENSEL_STATIC_DEFINE)
target_compile_definitions(sensel-dump-flash PRIVATE SENSEL_EXPORTS SENSEL_PRESSURE)
if(NOT WIN32)
    target_compile_options(sensel-dump-flash PRIVATE -ffp-contract=off)
endif()
set_target_properties(sensel-dump-flash PROPERTIES C_STANDARD 99)
if(WIN32)
    target_link_libraries(sensel-dump-flash PRIVATE setupapi advapi32)
elseif(APPLE)
    target_link_libraries(sensel-dump-flash PRIVATE "-framework IOKit" "-framework CoreFoundation")
endif()
install(TARGETS sensel-dump-flash RUNTIME DESTINATION ${CMAKE_INSTALL_BINDIR})
