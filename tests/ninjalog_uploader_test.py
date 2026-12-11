#!/usr/bin/env python3
# Copyright 2018 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import gzip
import http
import json
import os
import sys
import tempfile
import unittest
import unittest.mock
import urllib.error

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT_DIR)

import auth  # noqa: E402
import gclient_utils  # noqa: E402
import ninjalog_uploader  # noqa: E402


class NinjalogUploaderTest(unittest.TestCase):
    def test_parse_gn_args(self):
        gn_args, explicit_keys = ninjalog_uploader.ParseGNArgs(json.dumps([]))
        self.assertEqual(gn_args, {})
        self.assertEqual(explicit_keys, [])

        # Extract current configs from GN's output json.
        gn_args, explicit_keys = ninjalog_uploader.ParseGNArgs(
            json.dumps(
                [
                    {
                        "current": {
                            "value": "true",
                            "file": "//path/to/args.gn",
                        },
                        "default": {"value": "false"},
                        "name": "is_component_build",
                    },
                    {"default": {"value": '"x64"'}, "name": "host_cpu"},
                ]
            )
        )

        self.assertEqual(
            gn_args,
            {
                "is_component_build": "true",
                "host_cpu": "x64",
            },
        )
        self.assertEqual(explicit_keys, ["is_component_build"])

        gn_args, explicit_keys = ninjalog_uploader.ParseGNArgs(
            json.dumps(
                [
                    {
                        "current": {
                            "value": "true",
                            "file": "//.gn",
                        },
                        "default": {"value": "false"},
                        "name": "is_component_build",
                    },
                    {
                        "current": {
                            "value": "false",
                            "file": "//path/to/args.gn",
                        },
                        "default": {"value": "false"},
                        "name": "use_remoteexec",
                    },
                ]
            )
        )
        self.assertEqual(
            gn_args, {"is_component_build": "true", "use_remoteexec": "false"}
        )
        self.assertEqual(explicit_keys, ["use_remoteexec"])

        # Do not include sensitive information.
        with unittest.mock.patch("getpass.getuser", return_value="bob"):
            gn_args, explicit_keys = ninjalog_uploader.ParseGNArgs(
                json.dumps(
                    [
                        {
                            "current": {
                                "value": "xyz",
                                "file": "//path/to/args.gn",
                            },
                            "default": {"value": ""},
                            "name": "google_api_key",
                        },
                        {
                            "current": {
                                "value": "/home/bob/bobo",
                                "file": "//path/to/args.gn",
                            },
                            "default": {"value": ""},
                            "name": "path_with_homedir",
                        },
                    ]
                )
            )
            self.assertEqual(
                gn_args,
                {
                    "google_api_key": "<omitted>",
                    "path_with_homedir": "/home/$USER/bobo",
                },
            )

    def test_get_ninjalog(self):
        # No args => default to cwd.
        self.assertEqual(
            ninjalog_uploader.GetNinjalog(["ninja"]), "./.ninja_log"
        )

        # Specified by -C case.
        self.assertEqual(
            ninjalog_uploader.GetNinjalog(["ninja", "-C", "out/Release"]),
            "out/Release/.ninja_log",
        )
        self.assertEqual(
            ninjalog_uploader.GetNinjalog(["ninja", "-Cout/Release"]),
            "out/Release/.ninja_log",
        )

        # Invalid -C flag case.
        self.assertEqual(
            ninjalog_uploader.GetNinjalog(["ninja", "-C"]), "./.ninja_log"
        )

        # Multiple target directories => use the last directory.
        self.assertEqual(
            ninjalog_uploader.GetNinjalog(
                ["ninja", "-C", "out/Release", "-C", "out/Debug"]
            ),
            "out/Debug/.ninja_log",
        )

    def test_get_build_target_from_command_line(self):
        self.assertEqual(
            ninjalog_uploader.GetBuildTargetFromCommandLine(
                ["python3", "ninja.py", "chrome"]
            ),
            ["chrome"],
        )

        self.assertEqual(
            ninjalog_uploader.GetBuildTargetFromCommandLine(
                ["python3", "ninja.py"]
            ),
            [],
        )

        self.assertEqual(
            ninjalog_uploader.GetBuildTargetFromCommandLine(
                ["python3", "ninja.py", "-j", "1000", "chrome"]
            ),
            ["chrome"],
        )

        self.assertEqual(
            ninjalog_uploader.GetBuildTargetFromCommandLine(
                ["python3", "ninja.py", "chrome", "-j", "1000"]
            ),
            ["chrome"],
        )

        self.assertEqual(
            ninjalog_uploader.GetBuildTargetFromCommandLine(
                ["python3", "ninja.py", "-C", "chrome"]
            ),
            [],
        )

        self.assertEqual(
            ninjalog_uploader.GetBuildTargetFromCommandLine(
                ["python3", "ninja.py", "-Cout/Release", "chrome"]
            ),
            ["chrome"],
        )

        self.assertEqual(
            ninjalog_uploader.GetBuildTargetFromCommandLine(
                ["python3", "ninja.py", "-C", "out/Release", "chrome", "all"]
            ),
            ["chrome", "all"],
        )

    @unittest.skipIf(sys.platform == "win32", "posix path test")
    def test_get_build_target_from_command_line_filter_posix(self):
        self.assertEqual(
            ninjalog_uploader.GetBuildTargetFromCommandLine(
                [
                    "python3",
                    "ninja.py",
                    "-C",
                    "out/Release",
                    "chrome",
                    "all",
                    "/path/to/foo",
                    "-p",
                ]
            ),
            ["chrome", "all"],
        )

    @unittest.skipUnless(sys.platform == "win32", "Windows path test")
    def test_get_build_target_from_command_line_filter_win(self):
        self.assertEqual(
            ninjalog_uploader.GetBuildTargetFromCommandLine(
                [
                    "python3",
                    "ninja.py",
                    "-C",
                    "out/Release",
                    "chrome",
                    "all",
                    "C:\\path\\to\\foo",
                    "-p",
                ]
            ),
            ["chrome", "all"],
        )

    def test_get_j_flag(self):
        self.assertEqual(ninjalog_uploader.GetJflag(["ninja"]), None)

        self.assertEqual(
            ninjalog_uploader.GetJflag(["ninja", "-j", "1000"]), 1000
        )

        self.assertEqual(
            ninjalog_uploader.GetJflag(["ninja", "-j", "1000a"]), None
        )

        self.assertEqual(ninjalog_uploader.GetJflag(["ninja", "-j", "a"]), None)

        self.assertEqual(ninjalog_uploader.GetJflag(["ninja", "-j1000"]), 1000)

        self.assertEqual(ninjalog_uploader.GetJflag(["ninja", "-ja"]), None)

        self.assertEqual(ninjalog_uploader.GetJflag(["ninja", "-j"]), None)

    def test_get_gce_metadata(self):
        with unittest.mock.patch("urllib.request.urlopen") as urlopen_mock:
            urlopen_mock.side_effect = urllib.error.HTTPError(
                "http://test/not-found",
                http.HTTPStatus.NOT_FOUND,
                "not found",
                None,
                None,
            )
            self.assertEqual(ninjalog_uploader.GetGCEMetadata(), {})

        with unittest.mock.patch(
            "ninjalog_uploader._getGCEInfo"
        ) as getGCEInfo_mock:
            getGCEInfo_mock.return_value = {
                "instance": {
                    "machineType": "projects/12345/machineTypes/n2d-standard-128",
                },
                "project": {"projectId": "cloudtop-test"},
            }
            self.assertEqual(
                ninjalog_uploader.GetGCEMetadata(),
                {
                    "gce_machine_type": "n2d-standard-128",
                    "is_cloudtop": True,
                },
            )

        with unittest.mock.patch(
            "ninjalog_uploader._getGCEInfo"
        ) as getGCEInfo_mock:
            getGCEInfo_mock.return_value = {
                "instance": {
                    "machineType": "projects/12345/machineTypes/n2d-standard-128",
                },
                "project": {"projectId": "gce-project"},
            }
            self.assertEqual(
                ninjalog_uploader.GetGCEMetadata(),
                {
                    "gce_machine_type": "n2d-standard-128",
                },
            )

    @unittest.mock.patch("ninjalog_uploader.GetGCEMetadata")
    @unittest.mock.patch("ninjalog_uploader.ParseGNArgs")
    def test_get_metadata_with_edit_monitor_enabled(
        self, mock_parse_gn_args, mock_get_gce_metadata
    ):
        mock_parse_gn_args.return_value = ({}, [])
        mock_get_gce_metadata.return_value = {}

        metadata = ninjalog_uploader.GetMetadata(
            cmdline=["python3", "ninja.py", "chrome"],
            ninjalog=os.path.join("out", "Release", ".ninja_log"),
            exit_code=0,
            build_duration=123,
            user="user@example.com",
            edit_monitor_state="enabled",
        )

        self.assertEqual(metadata["edit_monitor_state"], "enabled")

    @unittest.mock.patch("ninjalog_uploader.GetGCEMetadata")
    @unittest.mock.patch("ninjalog_uploader.ParseGNArgs")
    def test_get_metadata_with_edit_monitor_unset(
        self, mock_parse_gn_args, mock_get_gce_metadata
    ):
        mock_parse_gn_args.return_value = ({}, [])
        mock_get_gce_metadata.return_value = {}

        metadata = ninjalog_uploader.GetMetadata(
            cmdline=["python3", "ninja.py", "chrome"],
            ninjalog=os.path.join("out", "Release", ".ninja_log"),
            exit_code=0,
            build_duration=123,
            user="user@example.com",
            edit_monitor_state="",
        )

        self.assertEqual(metadata["edit_monitor_state"], "")

    @unittest.mock.patch("ninjalog_uploader.GetGCEMetadata")
    @unittest.mock.patch("ninjalog_uploader.ParseGNArgs")
    def test_get_metadata_with_edit_monitor_disabled_opt_out(
        self, mock_parse_gn_args, mock_get_gce_metadata
    ):
        mock_parse_gn_args.return_value = ({}, [])
        mock_get_gce_metadata.return_value = {}

        metadata = ninjalog_uploader.GetMetadata(
            cmdline=["python3", "ninja.py", "chrome"],
            ninjalog=os.path.join("out", "Release", ".ninja_log"),
            exit_code=0,
            build_duration=123,
            user="user@example.com",
            edit_monitor_state="disabled_opt_out",
        )

        self.assertEqual(metadata["edit_monitor_state"], "disabled_opt_out")

    @unittest.mock.patch("platform.system", return_value="Windows")
    @unittest.mock.patch("ninjalog_uploader.GetGCEMetadata", return_value={})
    @unittest.mock.patch("ninjalog_uploader.ParseGNArgs", return_value=({}, []))
    @unittest.mock.patch("subprocess.check_output", return_value=b"[]")
    def test_get_metadata_gn_invocation_win32(
        self,
        mock_check_output,
        _mock_parse_gn_args,
        _mock_get_gce_metadata,
        _mock_platform_system,
    ):
        build_dir = os.path.join("out", "Release")
        with (
            unittest.mock.patch.object(sys, "platform", "win32"),
            unittest.mock.patch.dict(os.environ, {}, clear=True),
        ):
            ninjalog_uploader.GetMetadata(
                cmdline=["python3", "ninja.py", "chrome"],
                ninjalog=os.path.join(build_dir, ".ninja_log"),
                exit_code=0,
                build_duration=123,
                user="user@example.com",
                edit_monitor_state="",
            )
        mock_check_output.assert_called_once()
        called_args = mock_check_output.call_args[0][0]
        called_kwargs = mock_check_output.call_args[1]
        self.assertEqual(
            called_args,
            [
                sys.executable,
                ninjalog_uploader._GN_PY_PATH,
                "args",
                build_dir,
                "--list",
                "--json",
            ],
        )
        self.assertEqual(
            called_kwargs["env"].get("NoDefaultCurrentDirectoryInExePath"), "1"
        )

    @unittest.mock.patch("urllib.request.urlopen")
    @unittest.mock.patch("auth.Authenticator")
    def test_upload_ninjalog_attaches_bearer_token(
        self, mock_authenticator, mock_urlopen
    ):
        mock_authenticator.return_value.get_access_token.return_value = (
            auth.Token("test-access-token", None)
        )
        mock_resp = unittest.mock.MagicMock()
        mock_resp.status = http.HTTPStatus.OK
        mock_resp.headers = {}
        mock_resp.read.return_value = b"OK\n"
        mock_urlopen.return_value = mock_resp

        with tempfile.TemporaryDirectory() as tmpdir:
            log_path = os.path.join(tmpdir, ".ninja_log")
            with open(log_path, "w") as f:
                f.write("# ninja log v6\n100\t200\t0\tobj/a.o\tabcd\n")

            exit_code = ninjalog_uploader.UploadNinjaLog(
                "chromium-build-stats.appspot.com",
                log_path,
                {"user": "user@google.com"},
            )

        self.assertEqual(exit_code, 0)
        mock_urlopen.assert_called_once()
        req = mock_urlopen.call_args[0][0]
        self.assertEqual(
            req.full_url,
            "https://chromium-build-stats.appspot.com/upload_ninja_log/",
        )
        self.assertEqual(req.get_header("Content-encoding"), "gzip")
        self.assertEqual(
            req.get_header("Authorization"), "Bearer test-access-token"
        )
        self.assertEqual(
            mock_urlopen.call_args[1]["timeout"],
            gclient_utils.NETWORK_TIMEOUT,
        )
        decompressed = gzip.decompress(req.data).decode("utf-8")
        self.assertIn("# end of ninja log\n", decompressed)
        self.assertIn('"user": "user@google.com"', decompressed)

    @unittest.mock.patch("urllib.request.urlopen")
    @unittest.mock.patch("auth.Authenticator")
    def test_upload_ninjalog_login_required(
        self, mock_authenticator, mock_urlopen
    ):
        mock_authenticator.return_value.get_access_token.side_effect = (
            auth.LoginRequiredError()
        )

        exit_code = ninjalog_uploader.UploadNinjaLog(
            "chromium-build-stats.appspot.com",
            "unused/.ninja_log",
            {"user": "user@google.com"},
        )

        self.assertEqual(exit_code, 1)
        mock_urlopen.assert_not_called()

    @unittest.mock.patch("urllib.request.urlopen")
    @unittest.mock.patch("auth.Authenticator")
    def test_upload_ninjalog_http_error(self, mock_authenticator, mock_urlopen):
        mock_authenticator.return_value.get_access_token.return_value = (
            auth.Token("test-access-token", None)
        )
        mock_urlopen.side_effect = urllib.error.HTTPError(
            "https://chromium-build-stats.appspot.com/upload_ninja_log/",
            http.HTTPStatus.UNAUTHORIZED,
            "Unauthorized",
            None,
            None,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            log_path = os.path.join(tmpdir, ".ninja_log")
            with open(log_path, "w") as f:
                f.write("# ninja log v6\n100\t200\t0\tobj/a.o\tabcd\n")

            exit_code = ninjalog_uploader.UploadNinjaLog(
                "chromium-build-stats.appspot.com",
                log_path,
                {"user": "user@google.com"},
            )

        self.assertEqual(exit_code, 1)


if __name__ == "__main__":
    unittest.main()
