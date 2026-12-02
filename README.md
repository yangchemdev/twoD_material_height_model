# twoD_material_height_model

Predict the thickness of thin (< 15 nm) exfoliated 2D flakes from optical-microscope color, calibrated against AFM height.

- `height_model.ipynb`: load, fill missing RGB/HSV, contrast vs substrate, fit, 95 % prediction intervals, plots, export.
- `heightmodel.py`: the functions behind it (I/O, color conversion, `ContrastOLS` model, synthetic data).
- `data/example_synthetic.xlsx`: synthetic example input.

## Input (.xlsx, one worksheet, read by column position)

| col | content |
|---|---|
| 1 | thickness (nm); blank = predict this row |
| 2-7 | sample R, G, B (0-255), H (0-359 deg), S, V (%) |
| 8-13 | substrate R, G, B, H, S, V |
| 14 | comment (optional) |

For each of sample / substrate, either the RGB or the HSV group may be blank.

## Run

```
pip install -r requirements.txt
jupyter lab height_model.ipynb
```
Set `INPUT`, `FEATURES`, `DEGREE` in the first code cell. Results go to `<input>_results.xlsx`.
