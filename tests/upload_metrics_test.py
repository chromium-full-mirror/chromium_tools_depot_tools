#!/usr/bin/env vpython3
# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""Tests for upload_metrics.py."""

import os
import sys
import unittest
from unittest import mock

THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(THIS_DIR))

import upload_metrics  # noqa: E402


class UploadMetricsTest(unittest.TestCase):
    def test_timeout_is_ignored(self):
        with mock.patch("upload_metrics.input", return_value="{}"):
            with mock.patch(
                "upload_metrics.urllib.request.urlopen",
                side_effect=TimeoutError("timed out"),
            ):
                self.assertEqual(upload_metrics.main(), 0)


if __name__ == "__main__":
    unittest.main()
