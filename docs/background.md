# Background

Moved from CLAUDE.md: longer-term directions and references, not needed in every session.

## Possible future directions (not current work)

- **Port to Rust with `shakmaty`** (same author as python-chess) once feature definitions settle, for speed.
- **Minimal rule set** (separate project, on hold): distill a strong engine into the smallest readable rule set and measure strength against rule count. Do the discovered rules match textbook principles?
- **Constrained engines**: best play under a fixed budget of nodes, time, code size or energy.
- **Human perception model**: test on Lichess game data whether humans miss certain move geometries (long diagonals, backward moves) more often. If so, a human-like bot needs a "probability of noticing" each move.

## References

- Schut, Tomašev, McGrath, Hassabis, Paquet, Kim. "Bridging the human–AI knowledge gap through concept discovery and transfer in AlphaZero." *PNAS* 122(13), 2025. doi:10.1073/pnas.2406675122 (preprint arXiv:2310.16410).
- McGrath et al. "Acquisition of chess knowledge in AlphaZero." *PNAS*, 2022.
- Chase & Simon, "Perception in Chess," 1973; de Groot, *Thought and Choice in Chess*; Gobet & Simon, template theory, 1996; Bilalić et al. on the Einstellung effect, 2008.
- Flores Rios, *Chess Structures: A Grandmaster Guide*.
- Chess Programming Wiki: https://www.chessprogramming.org (SEE, evaluation, search).
