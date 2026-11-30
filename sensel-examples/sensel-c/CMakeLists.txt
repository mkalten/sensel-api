# Builds the four upstream sensel-c examples as test vehicles.
#
# These targets link the internal static library (sensel_teststatic from
# sensel-test) rather than the shared library: the shared library's install
# name is the absolute path /usr/local/lib/libSensel.dylib, so executables
# linked against the build-tree dylib would silently load any installed copy
# at runtime instead of the code under test. The examples' own Makefiles and
# IDE projects (for end users) correctly link the installed shared library.

set(SENSEL_EXAMPLES_RUNNER ${CMAKE_SOURCE_DIR}/sensel-test/examples/run_example.sh)

foreach(exnum 1 2 3 4)
    if(exnum EQUAL 1)
        set(exname hello-sensel)
        set(exbin hello_sensel)
        set(exmarker "Sensel Device:")
    elseif(exnum EQUAL 2)
        set(exname contacts)
        set(exbin contacts)
        set(exmarker "Press Enter")
    elseif(exnum EQUAL 3)
        set(exname forces)
        set(exbin forces)
        set(exmarker "Total Force")
    else()
        set(exname multi)
        set(exbin multi)
        set(exmarker "Press Enter")
    endif()

    add_executable(example_${exbin} example-${exnum}-${exname}/src/main.c)
    target_link_libraries(example_${exbin} PRIVATE sensel_teststatic)
    if(NOT WIN32)
        target_link_libraries(example_${exbin} PRIVATE pthread)
    endif()
    set_target_properties(example_${exbin} PROPERTIES C_STANDARD 99)

    add_test(NAME example_${exbin}
        COMMAND ${SENSEL_EXAMPLES_RUNNER} $<TARGET_FILE:example_${exbin}> "${exmarker}")
    set_tests_properties(example_${exbin} PROPERTIES SKIP_RETURN_CODE 77 TIMEOUT 30)
endforeach()
