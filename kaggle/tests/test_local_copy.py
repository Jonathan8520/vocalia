import os
import tempfile
import unittest

from pipeline import common


class CopyFilesTest(unittest.TestCase):
    def test_blocs_et_fichiers_vides(self):
        with tempfile.TemporaryDirectory() as t:
            data = {"a.bin": os.urandom(1000), "b/c.bin": os.urandom(37), "vide.json": b""}
            pairs = []
            for name, content in data.items():
                src = os.path.join(t, "src", name)
                os.makedirs(os.path.dirname(src), exist_ok=True)
                with open(src, "wb") as f:
                    f.write(content)
                pairs.append((src, os.path.join(t, "dst", name)))
            total = common.copy_files(pairs, workers=3, chunk=64)  # petits blocs : plusieurs blocs par fichier
            self.assertEqual(total, 1037)
            for name, content in data.items():
                with open(os.path.join(t, "dst", name), "rb") as f:
                    self.assertEqual(f.read(), content)

    def test_hors_kaggle_input_rien_n_est_copie(self):
        with tempfile.TemporaryDirectory() as t:
            self.assertEqual(common.local_copy(t, os.path.join(t, "x")), t)
            self.assertFalse(os.path.exists(os.path.join(t, "x")))

    def test_desactivable(self):
        os.environ["VOCALIA_LOCAL_COPY"] = "0"
        try:
            self.assertFalse(common.copy_allowed("/kaggle/input/x"))
        finally:
            del os.environ["VOCALIA_LOCAL_COPY"]
        self.assertTrue(common.copy_allowed("/kaggle/input/x"))


if __name__ == "__main__":
    unittest.main()
