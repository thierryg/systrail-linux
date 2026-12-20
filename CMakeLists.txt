# SysTrail - CMake build description.
#
# SysTrail is a pure Python application; CMake is provided for distributions and integrators
# that package with CMake (and for `ctest`). It installs:
#
#   * the Python package, either as sources under ${CMAKE_INSTALL_DATADIR}/systrail/lib with a
#     launcher script (default, no pip needed, PEP 668 friendly), or with `pip install --prefix`
#     when SYSTRAIL_USE_PIP=ON;
#   * the desktop launcher, the icon and the manual page;
#   * the desktop applets (GNOME Shell extension, KDE Plasma widget, XFCE genmon script) when
#     SYSTRAIL_INSTALL_APPLETS=ON.
#
# Typical use:
#   cmake -S . -B build -DCMAKE_INSTALL_PREFIX=/usr/local
#   cmake --build build
#   ctest --test-dir build --output-on-failure
#   cmake --install build            # or: DESTDIR=/tmp/stage cmake --install build
#   cmake --build build --target docs
#
# SPDX-License-Identifier: MIT

cmake_minimum_required(VERSION 3.16)
project(SysTrail VERSION 1.0.0
        DESCRIPTION "Linux system tray monitor"
        HOMEPAGE_URL "https://github.com/systrail/systrail-linux"
        LANGUAGES NONE)

# No compiled language is enabled, so GNUInstallDirs cannot guess the multiarch library
# directory; SysTrail installs no libraries, a fixed value avoids the warning.
set(CMAKE_INSTALL_LIBDIR "lib" CACHE PATH "Object code libraries (unused: pure Python project)")
include(GNUInstallDirs)
list(APPEND CMAKE_MODULE_PATH "${CMAKE_CURRENT_SOURCE_DIR}/cmake")
include(SysTrailHelpers)

option(SYSTRAIL_USE_PIP "Install the Python package with pip --prefix instead of copying sources" OFF)
option(SYSTRAIL_INSTALL_APPLETS "Install the GNOME, KDE Plasma and XFCE applets" ON)
option(SYSTRAIL_BUILD_TESTS "Register the unit tests with CTest" ON)

find_package(Python3 3.9 REQUIRED COMPONENTS Interpreter)
message(STATUS "SysTrail ${PROJECT_VERSION}: Python ${Python3_VERSION} (${Python3_EXECUTABLE})")

set(SYSTRAIL_SOURCE_PACKAGE "${CMAKE_CURRENT_SOURCE_DIR}/systrail")
set(SYSTRAIL_LIBDIR "${CMAKE_INSTALL_DATADIR}/systrail/lib")
set(SYSTRAIL_FULL_BINDIR "${CMAKE_INSTALL_FULL_BINDIR}")

# --- build step: generated files ---------------------------------------------------------------
# @BINDIR@ placeholders of the packaging templates (shared with install.sh).
set(BINDIR "${SYSTRAIL_FULL_BINDIR}")
configure_file(packaging/systrail.desktop.in "${CMAKE_CURRENT_BINARY_DIR}/systrail.desktop" @ONLY)
configure_file(packaging/systrail.service.in "${CMAKE_CURRENT_BINARY_DIR}/systrail.service" @ONLY)
systrail_write_launcher("${CMAKE_CURRENT_BINARY_DIR}/systrail"
                        "${Python3_EXECUTABLE}" "${CMAKE_INSTALL_FULL_DATADIR}/systrail/lib")

# Byte-compile check: `cmake --build` fails on a syntax error anywhere in the package. The
# bytecode goes to the build directory (PYTHONPYCACHEPREFIX), never into the source tree.
add_custom_target(compile ALL
    COMMAND "${CMAKE_COMMAND}" -E env "PYTHONPYCACHEPREFIX=${CMAKE_CURRENT_BINARY_DIR}/pycache"
            "${Python3_EXECUTABLE}" -m compileall -q "${SYSTRAIL_SOURCE_PACKAGE}"
    WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}"
    COMMENT "Byte-compiling the systrail package"
    VERBATIM)

# --- installation ------------------------------------------------------------------------------
if(SYSTRAIL_USE_PIP)
    install(CODE "
        set(_root \"\$ENV{DESTDIR}\")
        if(_root STREQUAL \"\")
            set(_root \"/\")
        endif()
        message(STATUS \"pip install --prefix ${CMAKE_INSTALL_PREFIX} (root \${_root})\")
        execute_process(
            COMMAND \"${Python3_EXECUTABLE}\" -m pip install --no-deps --no-build-isolation
                    --disable-pip-version-check --root \"\${_root}\"
                    --prefix \"${CMAKE_INSTALL_PREFIX}\" \"${CMAKE_CURRENT_SOURCE_DIR}\"
            RESULT_VARIABLE _rc)
        if(NOT _rc EQUAL 0)
            message(FATAL_ERROR \"pip install failed (\${_rc})\")
        endif()
    ")
else()
    install(DIRECTORY "${SYSTRAIL_SOURCE_PACKAGE}"
            DESTINATION "${SYSTRAIL_LIBDIR}"
            PATTERN "__pycache__" EXCLUDE
            PATTERN "*.pyc" EXCLUDE)
    install(PROGRAMS "${CMAKE_CURRENT_BINARY_DIR}/systrail" DESTINATION "${CMAKE_INSTALL_BINDIR}")
endif()

install(FILES "${CMAKE_CURRENT_BINARY_DIR}/systrail.desktop"
        DESTINATION "${CMAKE_INSTALL_DATADIR}/applications")
install(FILES packaging/systrail.svg
        DESTINATION "${CMAKE_INSTALL_DATADIR}/icons/hicolor/scalable/apps")
install(FILES packaging/systrail.1 DESTINATION "${CMAKE_INSTALL_MANDIR}/man1")
# The systemd user unit is shipped but not enabled (XDG autostart is the default mechanism).
install(FILES "${CMAKE_CURRENT_BINARY_DIR}/systrail.service"
        DESTINATION "${CMAKE_INSTALL_PREFIX}/lib/systemd/user")
install(FILES LICENSE README.md DESTINATION "${CMAKE_INSTALL_DOCDIR}" OPTIONAL)

if(SYSTRAIL_INSTALL_APPLETS)
    systrail_install_applets("${SYSTRAIL_SOURCE_PACKAGE}/applets")
endif()

# --- tests -------------------------------------------------------------------------------------
if(SYSTRAIL_BUILD_TESTS)
    enable_testing()
    # Prefer the project's development virtual environment when it exists (it has pytest).
    if(EXISTS "${CMAKE_CURRENT_SOURCE_DIR}/.venv/bin/python")
        set(_pytest_python "${CMAKE_CURRENT_SOURCE_DIR}/.venv/bin/python")
    else()
        set(_pytest_python "${Python3_EXECUTABLE}")
    endif()
    set(SYSTRAIL_TEST_PYTHON "${_pytest_python}" CACHE FILEPATH "Interpreter running pytest")
    add_test(NAME pytest
             COMMAND "${SYSTRAIL_TEST_PYTHON}" -m pytest -q -p no:cacheprovider
             WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}")
    set_tests_properties(pytest PROPERTIES
        ENVIRONMENT "QT_QPA_PLATFORM=offscreen;PYTHONPATH=${CMAKE_CURRENT_SOURCE_DIR}"
        TIMEOUT 900)
    add_test(NAME shell-syntax
             COMMAND bash -c "for f in install.sh uninstall.sh scripts/lib/*.sh; do bash -n \"$f\" || exit 1; done"
             WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}")
    find_program(SHELLCHECK_EXECUTABLE shellcheck)
    if(SHELLCHECK_EXECUTABLE)
        file(GLOB _shell_libs "${CMAKE_CURRENT_SOURCE_DIR}/scripts/lib/*.sh")
        add_test(NAME shellcheck
                 COMMAND "${SHELLCHECK_EXECUTABLE}" -x install.sh uninstall.sh ${_shell_libs}
                 WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}")
    endif()
endif()

# --- documentation -----------------------------------------------------------------------------
add_custom_target(docs
    COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/tools/md2pdf.py"
    WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}"
    COMMENT "Building docs/SysTrail-Architecture.pdf"
    VERBATIM)
