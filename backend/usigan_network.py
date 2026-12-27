"""Inference-only USIGAN generator matching the bundled checkpoints.

Adapted from MIXAILAB/USIGAN, models/networks.py (CC BY-NC-SA 4.0).
Source: https://github.com/MIXAILAB/USIGAN/blob/main/models/networks.py
See THIRD_PARTY_NOTICES.md for attribution and license information.

Training losses, feature extraction, and unused architecture variants are omitted.
Layer names/order, instance normalization, spectral normalization, and antialias
filters are retained so the original generator state dictionaries load strictly.
"""

import torch
from torch import nn
from torch.nn import functional as F


def _conv(in_channels, out_channels, kernel_size, spectral, padding=0):
    layer = nn.Conv2d(in_channels, out_channels, kernel_size, padding=padding, bias=True)
    # Legacy spectral_norm preserves the checkpoint's weight_orig/weight_u/weight_v
    # keys. Parametrizations.spectral_norm uses a different state-dict schema.
    return nn.utils.spectral_norm(layer) if spectral else layer


def _norm(channels):
    return nn.InstanceNorm2d(channels, affine=False, track_running_stats=False)


class Downsample(nn.Module):
    """The trained 3-tap binomial antialias filter, then stride-two sampling."""

    def __init__(self, channels):
        super().__init__()
        coefficients = torch.tensor([1.0, 2.0, 1.0])
        kernel = coefficients[:, None] * coefficients[None, :]
        kernel /= kernel.sum()
        self.register_buffer("filt", kernel[None, None].repeat(channels, 1, 1, 1))
        self.pad = nn.ReflectionPad2d(1)

    def forward(self, value):
        return F.conv2d(self.pad(value), self.filt, stride=2, groups=value.shape[1])


class Upsample(nn.Module):
    """The trained 4-tap upsampling filter with the upstream edge cropping."""

    def __init__(self, channels):
        super().__init__()
        coefficients = torch.tensor([1.0, 3.0, 3.0, 1.0])
        kernel = coefficients[:, None] * coefficients[None, :]
        kernel = kernel / kernel.sum() * 4
        self.register_buffer("filt", kernel[None, None].repeat(channels, 1, 1, 1))
        self.pad = nn.ReplicationPad2d(1)

    def forward(self, value):
        value = F.conv_transpose2d(
            self.pad(value), self.filt, stride=2, padding=2, groups=value.shape[1]
        )
        return value[:, :, 1:-1, 1:-1]


class ResnetBlock(nn.Module):
    def __init__(self, channels, spectral):
        super().__init__()
        self.conv_block = nn.Sequential(
            nn.ReflectionPad2d(1),
            _conv(channels, channels, 3, spectral),
            _norm(channels),
            nn.ReLU(inplace=True),
            nn.ReflectionPad2d(1),
            _conv(channels, channels, 3, spectral),
            _norm(channels),
        )

    def forward(self, value):
        return value + self.conv_block(value)


class ResnetGenerator(nn.Module):
    """RGB ResNet generator with two antialiased down/up-sampling stages."""

    def __init__(self, n_blocks=6, ngf=64, spectral=True):
        super().__init__()
        if n_blocks not in (6, 9):
            raise ValueError("Only the bundled 6- and 9-block generators are supported")
        if ngf < 1:
            raise ValueError("ngf must be positive")
        layers = [
            nn.ReflectionPad2d(3),
            _conv(3, ngf, 7, spectral),
            _norm(ngf),
            nn.ReLU(inplace=True),
        ]
        for channels in (ngf, ngf * 2):
            layers.extend([
                _conv(channels, channels * 2, 3, spectral, padding=1),
                _norm(channels * 2),
                nn.ReLU(inplace=True),
                Downsample(channels * 2),
            ])
        layers.extend(ResnetBlock(ngf * 4, spectral) for _ in range(n_blocks))
        for channels in (ngf * 4, ngf * 2):
            layers.extend([
                Upsample(channels),
                _conv(channels, channels // 2, 3, spectral, padding=1),
                _norm(channels // 2),
                nn.ReLU(inplace=True),
            ])
        layers.extend([
            nn.ReflectionPad2d(3),
            _conv(ngf, 3, 7, spectral),
            nn.Tanh(),
        ])
        self.model = nn.Sequential(*layers)

    def forward(self, value):
        return self.model(value)


def build_generator(n_blocks: int = 6, ngf: int = 64, spectral: bool = True) -> ResnetGenerator:
    """Construct a generator; the caller must strictly load weights and call eval()."""
    return ResnetGenerator(n_blocks=n_blocks, ngf=ngf, spectral=spectral)
