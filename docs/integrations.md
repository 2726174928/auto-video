# External engine orchestration

Keep each upstream engine in its own environment; their dependency versions can conflict.

- OpenFilm: install the official app/CLI and open exported `openfilm/film.html`. Keep the adjacent assets directory. Test compatibility against your installed version.
- MoneyPrinterTurbo: install and configure following its upstream README. Review generated or licensed output before using it as local footage here.
- Pixelle-Video: separately configure its model, ComfyUI or cloud services. No model service is supplied by auto-video.
- Cinema DNA: optional storyboard reference, not embedded prompts or code.

`auto-video engines` displays the source registry; it does not automatically install or launch third-party software.
