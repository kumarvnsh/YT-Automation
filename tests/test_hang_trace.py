from unittest import mock

from src import main as histold_main


def test_hang_trace_is_armed_with_default():
    with mock.patch("faulthandler.dump_traceback_later") as arm, mock.patch.dict("os.environ", {}, clear=False):
        import os
        os.environ.pop("HISTOLD_HANG_TRACE_SECONDS", None)
        histold_main._arm_hang_trace()
    arm.assert_called_once()
    assert arm.call_args.args[0] == histold_main.HANG_TRACE_SECONDS
    assert arm.call_args.kwargs["repeat"] is True


def test_hang_trace_can_be_turned_off():
    with mock.patch("faulthandler.dump_traceback_later") as arm, \
         mock.patch.dict("os.environ", {"HISTOLD_HANG_TRACE_SECONDS": "0"}):
        histold_main._arm_hang_trace()
    arm.assert_not_called()
