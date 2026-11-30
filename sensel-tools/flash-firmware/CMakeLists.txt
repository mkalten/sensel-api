# Builds the sensel-flash-firmware command-line tool — experimental
# .sensel firmware update utility. Compiles the library sources directly,
# like sensel-dump-flash, because the register/serial primitives used are
# library-internal.
set(SENSEL_LIB_SRC ${CMAKE_SOURCE_DIR}/sensel-lib/src)

if(WIN32)
    set(SENSEL_SERIAL_SRC ${SENSEL_LIB_SRC}/sensel_serial_win.c)
elseif(APPLE)
    set(SENSEL_SERIAL_SRC ${SENSEL_LIB_SRC}/sensel_serial_mac.c)
else()
    set(SENSEL_SERIAL_SRC ${SENSEL_LIB_SRC}/sensel_serial_linux.c)
endif()

add_executable(sensel-flash-firmware
    src/main.c
    ${SENSEL_LIB_SRC}/sensel.c
    ${SENSEL_LIB_SRC}/sensel_register.c
    ${SENSEL_LIB_SRC}/sensel_decompress.c
    ${SENSEL_SERIAL_SRC})
target_include_directories(sensel-flash-firmware PRIVATE ${SENSEL_LIB_SRC})
target_compile_definitions(sensel-flash-firmware PUBLIC SENSEL_STATIC_DEFINE)
target_compile_definitions(sensel-flash-firmware PRIVATE SENSEL_EXPORTS SENSEL_PRESSURE)
if(NOT WIN32)
    target_compile_options(sensel-flash-firmware PRIVATE -ffp-contract=off)
endif()
set_target_properties(sensel-flash-firmware PROPERTIES C_STANDARD 99)
if(WIN32)
    target_link_libraries(sensel-flash-firmware PRIVATE setupapi advapi32)
elseif(APPLE)
    target_link_libraries(sensel-flash-firmware PRIVATE "-framework IOKit" "-framework CoreFoundation")
endif()
install(TARGETS sensel-flash-firmware RUNTIME DESTINATION ${CMAKE_INSTALL_BINDIR})
