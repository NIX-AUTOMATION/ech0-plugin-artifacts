"""The fences hold (SEAMS.md 16:41): no test opens a window on the person's screen, by any road, and the plugin itself
shows nothing under ECH0_NO_DESKTOP=1. Each test here fails when its part of tests/conftest.py's fence is missing."""

import os
import subprocess
import webbrowser

import pytest

from fences import OpensTheDesktop


@pytest.mark.parametrize("argv", [["open", "-R", "/nowhere"], ["/usr/bin/open", "-b", "com.apple.finder"],
                                  ["osascript", "-e", "beep"], ["xdg-open", "/nowhere"],
                                  ["explorer", "/select,C:\\x"], ["sh", "-c", "open -R /nowhere"],
                                  ["env", "A=1", "open", "/nowhere"], "open -R /a/b", "true; osascript -e beep"])
def test_a_desktop_command_never_runs(argv):
    shell = isinstance(argv, str)
    with pytest.raises(OpensTheDesktop):
        subprocess.run(argv, shell=shell, check=False)
    with pytest.raises(OpensTheDesktop):
        subprocess.Popen(argv, shell=shell)
    with pytest.raises(OpensTheDesktop):
        subprocess.call(argv, shell=shell)
    with pytest.raises(OpensTheDesktop):
        subprocess.check_output(argv, shell=shell)


def test_os_system_and_spawn_are_fenced():
    with pytest.raises(OpensTheDesktop):
        os.system("open -R /nowhere")
    if hasattr(os, "posix_spawnp"):
        with pytest.raises(OpensTheDesktop):
            os.posix_spawnp("open", ["open", "-R", "/nowhere"], dict(os.environ))


def test_no_browser_window():
    for opens in (webbrowser.open, webbrowser.open_new, webbrowser.open_new_tab):
        with pytest.raises(OpensTheDesktop):
            opens("http://127.0.0.1:9/")


def test_every_process_a_test_starts_is_told_to_show_nothing():
    assert os.environ.get("ECH0_NO_DESKTOP") == "1"
    from ech0_plugin.platform import desktop

    assert desktop.allowed() is False


def test_the_reveal_shows_nothing_under_the_variable(tmp_path):
    """engine._mostrar_en_carpeta answers as if shown and runs nothing (the fence would raise if it did)."""
    from backend.engine import Engine

    assert Engine._mostrar_en_carpeta(object.__new__(Engine), tmp_path) is None


def test_other_commands_still_run():
    assert subprocess.run(["true"], check=False).returncode == 0
    assert subprocess.run("true", shell=True, check=False).returncode == 0
