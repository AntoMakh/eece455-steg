"""Export the pinned CIFAR-10 UNet to an ONNX graph that reads the official weights.

    python -m pip install -e ".[diffusion-export]"
    python experiments/diffusion/export_onnx.py

The committed graph (``src/diffusion_channel/resources/ddpm_cifar10_32_unet.onnx``)
stores no weights. Each parameter is an ONNX external-data reference to its
byte range inside the checkpoint's own ``diffusion_pytorch_model.safetensors``,
so ONNX Runtime reads the pinned Hugging Face file directly and the repository
stays small. Run this only when the graph must be regenerated.
"""

import argparse
import json
from pathlib import Path
import struct
import tempfile

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / "src" / "diffusion_channel" / "resources" / "ddpm_cifar10_32_unet.onnx"


# This checkpoint predates diffusers' attention renaming.
LEGACY_NAMES = {".to_q.": ".query.", ".to_k.": ".key.", ".to_v.": ".value.", ".to_out.0.": ".proj_attn."}


def checkpoint_name(initializer_name: str) -> str:
    name = initializer_name.removeprefix("model.")
    for new, old in LEGACY_NAMES.items():
        name = name.replace(new, old)
    return name


def safetensors_layout(path: Path) -> dict:
    with path.open("rb") as stream:
        size = struct.unpack("<Q", stream.read(8))[0]
        header = json.loads(stream.read(size))
    header.pop("__metadata__", None)
    return {name: (entry, 8 + size) for name, entry in header.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()

    import onnx
    import torch
    from diffusers import UNet2DModel
    from huggingface_hub import hf_hub_download

    from diffusion_channel.backend import WEIGHTS_FILE
    from diffusion_channel.generation import MODEL_ID, MODEL_REVISION

    weights = Path(hf_hub_download(MODEL_ID, WEIGHTS_FILE, revision=MODEL_REVISION))
    unet = UNet2DModel.from_pretrained(MODEL_ID, revision=MODEL_REVISION, use_safetensors=True).eval()

    class Wrapper(torch.nn.Module):
        def __init__(self, model):
            super().__init__()
            self.model = model

        def forward(self, sample, timestep):
            return self.model(sample, timestep).sample

    with tempfile.TemporaryDirectory() as directory:
        exported = Path(directory) / "unet.onnx"
        torch.onnx.export(
            Wrapper(unet), (torch.zeros(1, 3, 32, 32), torch.tensor([500], dtype=torch.int64)), str(exported),
            input_names=["sample", "timestep"], output_names=["noise"], opset_version=17,
            do_constant_folding=False, dynamo=False,
        )
        graph = onnx.load(str(exported))

    layout = safetensors_layout(weights)
    linked = 0
    for initializer in graph.graph.initializer:
        name = checkpoint_name(initializer.name)
        if name not in layout:
            continue
        entry, base = layout[name]
        if entry["dtype"] != "F32" or list(initializer.dims) != entry["shape"]:
            raise SystemExit(f"Shape or dtype mismatch for {name}")
        start, end = entry["data_offsets"]
        values = onnx.numpy_helper.to_array(initializer).reshape(-1)
        if not np.array_equal(values, np.fromfile(weights, dtype="<f4", count=values.size, offset=base + start)):
            raise SystemExit(f"Weight bytes differ for {name}")
        initializer.ClearField("raw_data")
        initializer.ClearField("float_data")
        initializer.data_location = onnx.TensorProto.EXTERNAL
        del initializer.external_data[:]
        for key, value in {"location": WEIGHTS_FILE, "offset": str(base + start), "length": str(end - start)}.items():
            entry_proto = initializer.external_data.add()
            entry_proto.key, entry_proto.value = key, value
        linked += 1
    used = {checkpoint_name(initializer.name) for initializer in graph.graph.initializer}
    missing = sorted(set(layout) - used)
    inline = [i.name for i in graph.graph.initializer if i.data_location != onnx.TensorProto.EXTERNAL and i.ByteSize() > 4096]
    if inline:
        raise SystemExit(f"Large initializers were not linked to the checkpoint: {inline[:10]}")
    if missing:
        print(json.dumps({"checkpoint_tensors_unused_by_graph": missing}))
    graph.doc_string = f"{MODEL_ID}@{MODEL_REVISION} UNet; weights are external references into {WEIGHTS_FILE}."
    args.output.write_bytes(graph.SerializeToString())
    print(json.dumps({"output": str(args.output), "bytes": args.output.stat().st_size, "linked_tensors": linked}))


if __name__ == "__main__":
    main()
