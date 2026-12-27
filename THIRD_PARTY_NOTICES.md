# USIGAN

`backend/usigan_network.py` is an inference-only adaptation of the generator in
[MIXAILAB/USIGAN](https://github.com/MIXAILAB/USIGAN), by the USIGAN authors.
The source is
[`models/networks.py`](https://github.com/MIXAILAB/USIGAN/blob/main/models/networks.py).

USIGAN is licensed under
[Creative Commons Attribution-NonCommercial-ShareAlike 4.0 International](https://creativecommons.org/licenses/by-nc-sa/4.0/).
The adapted generator is provided under the same license. The upstream license
text is available in
[`LICENSE.md`](https://github.com/MIXAILAB/USIGAN/blob/main/LICENSE.md).

Changes made for this project: removed training code and unused model variants;
retained the RGB ResNet generator, instance normalization, optional spectral
normalization, and antialiased sampling needed by the bundled checkpoints;
simplified constructors and added a `build_generator` entry point.

The upstream generator also acknowledges Justin Johnson's
[fast-neural-style](https://github.com/jcjohnson/fast-neural-style) implementation.
