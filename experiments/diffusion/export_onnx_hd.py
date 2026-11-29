"""Export a pinned 256 px Google DDPM UNet to an ONNX graph that reads the official weights.

    python -m pip install -e ".[diffusion-export]"
    python experiments/diffusion/export_onnx_hd.py bedroom

These checkpoints only ship ``diffusion_pytorch_model.bin``, a PyTorch zip whose
tensor entries are stored uncompressed. ``diffusion_channel.torch_zip`` finds
each tensor's byte range in that file, and every graph initializer becomes an
ONNX external-data reference to it. The committed graph therefore holds no
weights, and ONNX Runtime reads the pinned Hugging Face file directly.
"""

import argparse
import json
from pathlib import Path
import tempfile

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
LEGACY_NAMES = {".to_q.": ".query.", ".to_k.": ".key.", ".to_v.": ".value.", ".to_out.0.": ".proj_attn."}


def checkpoint_name(initializer_name: str, available) -> str:
    name = initializer_name.removeprefix("model.")
    if name in available:
        return name
    for new, old in LEGACY_NAMES.items():
        name = name.replace(new, old)
    return name


def main():
    from diffusion_channel.hd_backend import MODELS, WEIGHTS_FILE, resource_path

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("subject", choices=sorted(MODELS))
    args = parser.parse_args()
    spec = MODELS[args.subject]

    import onnx
    import torch
    from diffusers import UNet2DModel
    from huggingface_hub import hf_hub_download

    from diffusion_channel.torch_zip import index_checkpoint

    weights = Path(hf_hub_download(spec.repo, WEIGHTS_FILE, revision=spec.revision))
    unet = UNet2DModel.from_pretrained(spec.repo, revision=spec.revision).eval()

    class Wrapper(torch.nn.Module):
        def __init__(self, model):
            super().__init__()
            self.model = model

        def forward(self, sample, timestep):
            return self.model(sample, timestep).sample

    with tempfile.TemporaryDirectory() as directory:
        exported = Path(directory) / "unet.onnx"
        torch.onnx.export(
            Wrapper(unet), (torch.zeros(1, 3, 256, 256), torch.tensor([500], dtype=torch.int64)), str(exported),
            input_names=["sample", "timestep"], output_names=["noise"], opset_version=17,
            do_constant_folding=False, dynamo=False,
        )
        graph = onnx.load(str(exported))

    ranges = index_checkpoint(weights)
    # The exporter deduplicates parameters with identical values (in these checkpoints
    # some biases repeat) and aliases them with Identity nodes. One graph serves every
    # subject, so give each alias its own initializer pointing at its own bytes.
    initializer_names = {i.name for i in graph.graph.initializer}
    for node in list(graph.graph.node):
        if node.op_type == "Identity" and node.input[0] in initializer_names and \
                checkpoint_name(node.output[0], ranges) in ranges:
            source = next(i for i in graph.graph.initializer if i.name == node.input[0])
            alias = graph.graph.initializer.add()
            alias.CopyFrom(source)
            alias.name = node.output[0]
            graph.graph.node.remove(node)
    named = {i.name: checkpoint_name(i.name, ranges) for i in graph.graph.initializer}
    linked = 0
    for initializer in graph.graph.initializer:
        name = named[initializer.name]
        if name not in ranges:
            continue
        entry = ranges[name]
        if entry.dtype != "float32" or tuple(initializer.dims) != entry.shape:
            raise SystemExit(f"Shape or dtype mismatch for {name}")
        values = onnx.numpy_helper.to_array(initializer).reshape(-1)
        if not np.array_equal(values, np.fromfile(weights, dtype="<f4", count=values.size, offset=entry.offset)):
            raise SystemExit(f"Weight bytes differ for {name}")
        initializer.ClearField("raw_data")
        initializer.ClearField("float_data")
        initializer.data_location = onnx.TensorProto.EXTERNAL
        del initializer.external_data[:]
        for key, value in {"location": WEIGHTS_FILE, "offset": str(entry.offset), "length": str(entry.length)}.items():
            item = initializer.external_data.add()
            item.key, item.value = key, value
        linked += 1
    missing = sorted(set(ranges) - set(named.values()))
    if missing:
        raise SystemExit(f"Checkpoint tensors not linked into the graph: {missing[:10]}")
    inline = [i.name for i in graph.graph.initializer if i.data_location != onnx.TensorProto.EXTERNAL]
    print(json.dumps({"inline_constants": len(inline)}))
    graph.doc_string = f"{spec.repo}@{spec.revision} UNet; weights are external references into {WEIGHTS_FILE}."
    output = resource_path(spec)
    output.write_bytes(graph.SerializeToString())
    print(json.dumps({"output": str(output), "bytes": output.stat().st_size, "linked_tensors": linked}))


if __name__ == "__main__":
    main()
