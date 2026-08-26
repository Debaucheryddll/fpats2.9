FPATS Stage 8 full board restore
================================

Target state:
- linien_common: complete Stage 7 board payload
- linien_server: complete Stage 7 board payload
- gateware.bin and csrmap.py: Stage 8 spike-fix pair
- linien-server.service: Stage 7 service definition

This package intentionally does not change NumPy, SciPy, Debian packages,
device-tree files, Red Pitaya OS files, or persisted Linien parameters.
The installer backs up the current project directories and parameters.json
before installing the target files.

Expected Stage 8 FPGA hashes:
e56902217d9da0a0c370c01f75cc697d928f56769d105ec2c6a5f7cbb20655fd  gateware.bin
5ac6dffb83391ea817d4f9994e31b1cc9387772a5246f3f3b5adfc68f9e97e43  csrmap.py
