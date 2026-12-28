import argparse
import sys
from pathlib import Path

import h5py

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from util import recover_fits_from_h5


def check_file(path: Path) -> None:
    """Attempt to decode a single HDF5 file using recover_fits_from_h5."""
    print(f"=== Testing {path} ===")

    with h5py.File(path, "r") as f:
        print("  ch_vals dtype:", f["ch_vals"].dtype)
        shape = tuple(f["ch_vals"].attrs["original_shape"])
    meta, data = recover_fits_from_h5(str(path), return_data=True)
    if data.shape != shape or len(meta["cfreqs"]) != shape[1]:
        raise ValueError(f"Unexpected shape {data.shape} or frequency count for {path}")
    print("  recover_fits_from_h5: OK", data.shape)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Quick HDF5 sanity checks for ovro-lwa-refra-manual.")
    parser.add_argument(
        "paths",
        nargs="*",
        type=Path,
        help="HDF5 files to test (defaults to all *.hdf* in ./data)",
    )
    args = parser.parse_args(argv)

    files: list[Path]
    if args.paths:
        files = args.paths
    else:
        data_dir = Path(__file__).resolve().parent.parent / "data"
        exts = {".hdf", ".hdf5", ".h5"}
        files = sorted(p for p in data_dir.glob("*") if p.is_file() and p.suffix in exts)

    if not files:
        print("No HDF5 files found to test.")
        return 0

    for fpath in files:
        check_file(fpath)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

