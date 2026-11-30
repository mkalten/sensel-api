# Builds the sensel-probe hardware diagnostic tool against the library
# target from the same build (shared or static, following
# BUILD_SHARED_LIBS). It only uses the public API.
add_executable(sensel-probe src/main.c)
target_link_libraries(sensel-probe PRIVATE sensel)
set_target_properties(sensel-probe PROPERTIES C_STANDARD 99)
install(TARGETS sensel-probe RUNTIME DESTINATION ${CMAKE_INSTALL_BINDIR})
