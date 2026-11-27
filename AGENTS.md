# Development and content rules

- Keep source footage, narration, outputs, caches, secrets, model weights and binaries outside Git.
- Reviewed rendering discards original audio, uses authorized narration/music and adds no text overlays.
- Inspect actual footage and record usable ranges; deterministic sampling is not semantic review.
- Do not overwrite edited timelines by default. Preserve versions.
- Technical decode checks do not prove subjective content or voice quality.
- Run unit tests and synthetic smoke checks after changing rendering code.
- Use a project virtual environment, not system-wide package installation.
