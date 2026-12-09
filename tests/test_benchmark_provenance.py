import platform
import unittest

from scripts.benchmark_frameworks import source_hash
from verification.provenance import benchmark_digest, hashes


class BenchmarkProvenance(unittest.TestCase):
    def test_recorded_os_digest_matches_benchmark_without_rewriting_source(self):
        self.assertEqual(benchmark_digest(platform.system()), source_hash())
        self.assertNotEqual(benchmark_digest("Linux"), benchmark_digest("Windows"))
        self.assertNotEqual(benchmark_digest(platform.system()), hashes()["source_sha256"])
