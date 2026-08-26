import ast
import pickle
import textwrap
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
GUI_PACKAGE = PROJECT_ROOT / "linien-gui" / "linien_gui"


def _load_method(path: Path, class_name: str, method_name: str, namespace: dict):
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    class_node = next(
        node
        for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name == class_name
    )
    method_node = next(
        node
        for node in class_node.body
        if isinstance(node, ast.FunctionDef) and node.name == method_name
    )
    method_source = ast.get_source_segment(source, method_node)
    assert method_source is not None
    exec(textwrap.dedent(method_source), namespace)
    return namespace[method_name]


def test_removed_runtime_placeholders_are_not_referenced():
    source = (GUI_PACKAGE / "ui" / "main_window.py").read_text(
        encoding="utf-8"
    )

    for removed_name in (
        "update_std",
        "powerAValueLabel",
        "powerBValueLabel",
        "kalmanXValueLabel",
        "kalmanFValueLabel",
        "kalmanTValueLabel",
        "scanTrackerTimeValueLabel",
        "pidKpValueLabel",
        "pidKiValueLabel",
        "pidKdValueLabel",
        "pidOutputValueLabel",
    ):
        assert removed_name not in source


def test_plot_dispatch_continues_after_one_callback_fails():
    logged_exceptions = []

    class Logger:
        @staticmethod
        def exception(*args):
            logged_exceptions.append(args)

        @staticmethod
        def info(*_args):
            pass

    dispatch = _load_method(
        GUI_PACKAGE / "app.py",
        "LinienApp",
        "_dispatch_to_plot_data",
        {"pickle": pickle, "logger": Logger(), "monotonic": lambda: 1.0},
    )
    received = []
    app = type("App", (), {})()
    app.record_plot_data = lambda value: None
    app._connection_perf_first_plot_logged = False

    def failing_callback(data):
        raise RuntimeError("expected test failure")

    app._decoded_to_plot_callbacks = [
        failing_callback,
        lambda data: received.append(data),
    ]
    payload = {"error_signal": 1, "amplitude_signal_a": 2.0}

    dispatch(app, payload)

    assert received == [payload]
    assert len(logged_exceptions) == 1
