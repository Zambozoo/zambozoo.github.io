import torch

if not hasattr(torch.jit, "script"):
    torch.jit.script = lambda fn: fn

import dac

# 1. Load pretrained or fine-tuned DAC checkpoint (e.g., 24kHz or 16kHz)
model_path = dac.utils.download(model_type="24khz")
model = dac.DAC.load(model_path).eval()

class DACDecoderOnly(torch.nn.Module):
    def __init__(self, dac_model):
        super().__init__()
        self.quantizer = dac_model.quantizer
        self.decoder = dac_model.decoder

    def forward(self, codes: torch.Tensor) -> torch.Tensor:
        # codes shape: [batch=1, n_codebooks, n_frames] (int64)
        z_q, _, _ = self.quantizer.from_codes(codes)
        audio = self.decoder(z_q)  # shape: [1, 1, samples]
        return audio.squeeze(0).squeeze(0)

decoder_only = DACDecoderOnly(model).eval()

# Example dummy input matching your 20 KB card budget:
# e.g., 12 codebooks x 1,125 frames (15s @ 75 Hz) -> ~16.8 KB packed at 10 bits/code
dummy_codes = torch.zeros((1, 12, 1125), dtype=torch.int64)

torch.onnx.export(
    decoder_only,
    dummy_codes,
    "dac_decoder.onnx",
    input_names=["codes"],
    output_names=["pcm"],
    dynamic_axes={"codes": {2: "n_frames"}, "pcm": {0: "samples"}},
    opset_version=17,
)