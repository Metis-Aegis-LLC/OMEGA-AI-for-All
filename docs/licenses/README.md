# Third-party pieces and their licences

Omega Lab itself is under the GNU Affero General Public License v3.0 (see `LICENSE` at the top of the repo).
These pieces ship with it under their own licences, all compatible with AGPL-3.0:

| Piece | Where | Licence | File |
| --- | --- | --- | --- |
| Fraunces font | `web/fonts/fraunces_*.ttf` | SIL Open Font License 1.1 | `Fraunces-OFL.txt` |
| DM Sans font | `web/fonts/dmsans_*.ttf` | SIL Open Font License 1.1 | `DMSans-OFL.txt` |
| Element data other than atomic weights | `web/data/elements.json` | MIT (the `mendeleev` package) | `mendeleev-MIT.txt` |
| App icon's Ω (drawn into `web/icons/*.png`) | `web/icons/` | Glyph from Noto Serif Display, SIL Open Font License 1.1 | — |
| Standard atomic weights | `web/data/elements.json` | Facts published by IUPAC CIAAW (2024); not copyrightable | — |

Code and data ported from Pŷr and Hermēneus come from Metis Aegis's own apps and are released here under
AGPL-3.0.

## Downloaded at run time, not shipped

These are fetched on the user's machine when they choose to, and keep their own licences:

- Python packages in `requirements.txt` (MIT, BSD, Apache-2.0, PSF-style: all compatible).
- sherpa-onnx (Apache-2.0); Omnilingual ASR (Meta, Apache-2.0); Supertonic 3 voices (Supertone Inc.,
  BigScience OpenRAIL-M, with use restrictions OMEGA shows before the download).
- Models the person picks for the swapper, each under its own licence (for example Z-Image-Turbo and
  FLUX.2 klein 4B are Apache-2.0).
- Pictures from Wikipedia and Wikimedia Commons shown in lessons, each credited with its author and licence.
