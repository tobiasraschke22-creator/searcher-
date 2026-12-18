"""Speichert große Gewichte eines ONNX-Modells als float16 (halbe Dateigröße) und wandelt sie beim Laden per
Cast-Knoten zurück nach float32. Gerechnet wird weiter in float32 -> praktisch gleiche Ergebnisse.
Aufruf: python halbieren.py ein.onnx aus.onnx"""
import sys, onnx, numpy as np
from onnx import numpy_helper, helper, TensorProto

m = onnx.load(sys.argv[1])
g = m.graph
casts, n = [], 0
for init in list(g.initializer):
    if init.data_type != TensorProto.FLOAT:
        continue
    a = numpy_helper.to_array(init)
    if a.size < 1024:
        continue
    half = numpy_helper.from_array(a.astype(np.float16), init.name + "__f16")
    g.initializer.remove(init)
    g.initializer.append(half)
    casts.append(helper.make_node("Cast", [half.name], [init.name], to=TensorProto.FLOAT, name=init.name + "__cast"))
    n += 1
for c in reversed(casts):
    g.node.insert(0, c)
onnx.save(m, sys.argv[2])
print(f"{n} Gewichte halbiert -> {sys.argv[2]}")
