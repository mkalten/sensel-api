# Builds the sensel-disable-serial-block command-line tool against the
# library target from the same build (shared or static, following
# BUILD_SHARED_LIBS), so the binary always matches the code under test.
add_executable(sensel-disable-serial-block src/main.c)
target_link_libraries(sensel-disable-serial-block PRIVATE sensel)
set_target_properties(sensel-disable-serial-block PROPERTIES C_STANDARD 99)
install(TARGETS sensel-disable-serial-block RUNTIME DESTINATION ${CMAKE_INSTALL_BINDIR})
