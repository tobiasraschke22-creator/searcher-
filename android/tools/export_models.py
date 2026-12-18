"""Exportiert die KI-Modelle der Windows-Version (sentence-transformers) als ONNX für die Android-App.

Ausgabe (Ordner als Argument, z. B. app/src/main/assets/modelle):
  bild.onnx    Bild -> 512er Vektor (CLIP ViT-B/32), Eingabe pixel_values [N,3,224,224]
  text.onnx    Text -> 512er Vektor (mehrsprachig), Eingaben input_ids, attention_mask [N,L] (int64)
  vocab.txt    Wortschatz für den Tokenizer
Die Vektoren müssen zu denen der Windows-Version passen, damit die index.db weiter benutzt werden kann.
Verkleinerung (gemessen gegen die Windows-Version, Kosinus-Ähnlichkeit der Vektoren):
  bild: Gewichte als float16 gespeichert (0.9999998); int8 wäre zu ungenau (0.95)
  text: Wort-Tabelle int8, restliche Gewichte float16 (0.9999)"""
import os, sys, shutil
import numpy as np, torch
from sentence_transformers import SentenceTransformer

out = sys.argv[1]
os.makedirs(out, exist_ok=True)
torch.set_grad_enabled(False)


class ImageEnc(torch.nn.Module):
    def __init__(self, clip):
        super().__init__(); self.clip = clip

    def forward(self, pixel_values):
        v = self.clip.visual_projection(self.clip.vision_model(pixel_values=pixel_values).pooler_output)
        return v / v.norm(dim=-1, keepdim=True)


class TextEnc(torch.nn.Module):
    def __init__(self, bert, dense):
        super().__init__(); self.bert = bert; self.dense = dense

    def forward(self, input_ids, attention_mask):
        h = self.bert(input_ids=input_ids, attention_mask=attention_mask).last_hidden_state
        m = attention_mask.unsqueeze(-1).to(h.dtype)
        pooled = (h * m).sum(1) / m.sum(1).clamp(min=1e-9)
        v = self.dense(pooled)
        return v / v.norm(dim=-1, keepdim=True)


img_st = SentenceTransformer("clip-ViT-B-32", device="cpu")
txt_st = SentenceTransformer("clip-ViT-B-32-multilingual-v1", device="cpu")
clip = img_st[0].model if hasattr(img_st[0], "model") else img_st[0].auto_model
clip.eval()
bert = txt_st[0].auto_model.eval()
dense_mod = txt_st[2]
lin = dense_mod.linear if hasattr(dense_mod, "linear") else dense_mod
ie, te = ImageEnc(clip).eval(), TextEnc(bert, lin).eval()

kw = dict(opset_version=17, do_constant_folding=True, dynamo=False)
torch.onnx.export(ie, (torch.randn(1, 3, 224, 224),), os.path.join(out, "bild_fp32.onnx"),
                  input_names=["pixel_values"], output_names=["embedding"],
                  dynamic_axes={"pixel_values": {0: "n"}, "embedding": {0: "n"}}, **kw)
ids = torch.tensor([[101, 15544, 102]]); am = torch.ones_like(ids)
torch.onnx.export(te, (ids, am), os.path.join(out, "text_fp32.onnx"),
                  input_names=["input_ids", "attention_mask"], output_names=["embedding"],
                  dynamic_axes={"input_ids": {0: "n", 1: "l"}, "attention_mask": {0: "n", 1: "l"}, "embedding": {0: "n"}}, **kw)

# Wortschatz (WordPiece) der Original-Dateien
from huggingface_hub import snapshot_download
shutil.copy(os.path.join(snapshot_download("sentence-transformers/clip-ViT-B-32-multilingual-v1"), "vocab.txt"), out)

from onnxruntime.quantization import quantize_dynamic, QuantType
here = os.path.dirname(os.path.abspath(__file__))
def halbieren(src, dst):
    import subprocess
    subprocess.check_call([sys.executable, os.path.join(here, "halbieren.py"), src, dst])
quantize_dynamic(os.path.join(out, "text_fp32.onnx"), os.path.join(out, "text_g8.onnx"),
                 op_types_to_quantize=["Gather"], weight_type=QuantType.QInt8)
halbieren(os.path.join(out, "text_g8.onnx"), os.path.join(out, "text.onnx"))
halbieren(os.path.join(out, "bild_fp32.onnx"), os.path.join(out, "bild.onnx"))
for f in ("text_fp32.onnx", "text_g8.onnx", "bild_fp32.onnx"):
    os.remove(os.path.join(out, f))
for f in os.listdir(out):
    if f.endswith(".data") or f.endswith(".onnx.data"):
        print("WARNUNG: externe Gewichtsdatei", f)
print({f: round(os.path.getsize(os.path.join(out, f)) / 1048576, 1) for f in os.listdir(out)})
