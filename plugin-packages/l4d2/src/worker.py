"""Run external conversion tools without opening console windows in Studio."""
import os
import subprocess


def run_tool(*args, **kwargs):
    if os.name == 'nt' and os.environ.get('BP_STUDIO_GUI') == '1':
        kwargs.setdefault('creationflags', subprocess.CREATE_NO_WINDOW)
    return subprocess.run(*args, **kwargs)
