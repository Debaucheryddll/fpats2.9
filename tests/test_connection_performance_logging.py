from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_connection_performance_log_markers_are_present():
    expected_markers = {
        "linien-client/linien_client/connection.py": (
            "CONN_PERF client rpyc_connect",
            "CONN_PERF client version_check",
            "CONN_PERF client connect_total",
        ),
        "linien-client/linien_client/remote_parameters.py": (
            "CONN_PERF client parameter_sync",
            "CONN_PERF client parameter_proxy_build",
            "CONN_PERF client listener_registration_queued",
        ),
        "linien-gui/linien_gui/app.py": (
            "CONN_PERF gui client_connected_total",
            "CONN_PERF gui first_to_plot_dispatch",
        ),
        "linien-server/linien_server/server.py": (
            "CONN_PERF server init_parameter_sync",
            "CONN_PERF server register_remote_listeners",
            "CONN_PERF server changed_parameters_queue_slow",
            "CONN_PERF server first_scope_frame_publish",
            "CONN_PERF server write_registers",
        ),
    }

    for relative_path, markers in expected_markers.items():
        source = (PROJECT_ROOT / relative_path).read_text(encoding="utf-8")
        for marker in markers:
            assert marker in source
