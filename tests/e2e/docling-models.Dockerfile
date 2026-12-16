FROM python:3.12-slim

ARG REVISION=8f39ad3c0b4c58e9c2d2c84a38465abf757272d8
ARG BASE_URL=https://huggingface.co/docling-project/docling-layout-heron/resolve

WORKDIR /models/docling-project--docling-layout-heron

ADD --chmod=644 --checksum=sha256:fdea30805ce2f5666b147fca941dcdd27ad468e27d6ed21902207d3da056a97d \
    ${BASE_URL}/${REVISION}/config.json ./
ADD --chmod=644 --checksum=sha256:cd38cd59999e7a95d68e487fbe5132df3d4e5c32a0836add57e6126ba0c4eaf1 \
    ${BASE_URL}/${REVISION}/preprocessor_config.json ./
ADD --chmod=644 --checksum=sha256:00333a43451945aaf89db8ca9c0a17e75d1537c17db60fdb91aa95f4c7929e0c \
    ${BASE_URL}/${REVISION}/model.safetensors ./
