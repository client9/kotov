"""Stream compressed text and check the decompressor when the reader reaches EOF."""

import io
import subprocess
from contextlib import contextmanager


class _ZstdText(io.TextIOWrapper):
    reached_eof = False

    def read(self, size=-1):
        data = super().read(size)
        self.reached_eof |= size < 0 or len(data) < size
        return data

    def readline(self, size=-1):
        line = super().readline(size)
        self.reached_eof |= size != 0 and not line
        return line

    def __next__(self):
        line = self.readline()
        if not line:
            raise StopIteration
        return line


@contextmanager
def open_zstd(path, **text_options):
    with subprocess.Popen(["zstd", "-dc", "--", path], stdout=subprocess.PIPE) as process:
        with _ZstdText(process.stdout, encoding="utf-8", **text_options) as stream:
            try:
                yield stream
                if stream.reached_eof and (status := process.wait()):
                    raise subprocess.CalledProcessError(status, process.args)
            finally:
                # Consumers can stop before EOF when they have collected enough rows.
                if process.poll() is None:
                    process.terminate()
