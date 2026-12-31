"""Startpunkt für PyInstaller, entspricht `python3 -m endoskop`."""
import runpy

runpy.run_module("endoskop", run_name="__main__", alter_sys=True)
