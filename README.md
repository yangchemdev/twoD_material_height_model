# twoD_material_height_model

Estimate the thickness of thin (< 15 nm) exfoliated 2D flakes from their optical-microscope color, using AFM-calibrated flakes on the same substrate.

| file | role |
|---|---|
| `databook.py` | maintain the data book: fill missing RGB/HSV, add entries from an image |
| `model.py` | fit and compare models, predict new flakes with 95 % CI, save, plot |
| `heightmodel.py` | shared code (I/O, color conversion, models) |
| `data/example_book.xlsx`, `data/example_new.xlsx` | synthetic examples |

## Data book layout (.xlsx, first worksheet, by column position)

| col | content |
|---|---|
| 1 | thickness (nm); blank in a new-entry file |
| 2-7 | sample R, G, B (0-255), H (0-359 deg), S, V (%) |
| 8-13 | substrate R, G, B, H, S, V |
| 14 | comment (optional) |

For sample and substrate, either the RGB or the HSV group may be blank. New-entry files use the same layout with column 1 empty.

## Usage

```
pip install -r requirements.txt

# data book
python databook.py fill BOOK.xlsx                 # fill empty RGB/HSV cells (backup kept)
python databook.py add-image BOOK.xlsx IMG.tif    # outline flake, then substrate; type AFM height
python databook.py add-image --gui                # pick book and image in dialogs

# model (default: intensity model)
python model.py BOOK.xlsx                         # fit, prompt, save, plot
python model.py BOOK.xlsx --model both            # fit and compare both models
python model.py BOOK.xlsx --predict NEW.xlsx      # also write NEW_predicted.xlsx
python model.py BOOK.xlsx --no-prompt --no-save --no-plot   # fit + LOO error only
python model.py --gui                             # pick book (+ file to predict) in dialogs
python model.py -h                                # all options
```

In `add-image`: left-click the polygon vertices, Backspace removes the last one, Enter closes the loop. Each color is the per-channel mean of the middle 90 % of pixel values (5 % trimmed from each end).

## Models

Contrast C = (I_sub - I_flake) / I_sub. Choose with `--model intensity | three-channels | both` (default `intensity`).

- **intensity:** thickness = c0 + c1 C + c2 C^2, with C the combined intensity contrast (default I = (R+G+B)/3; `--intensity C_L` uses luminance, `C_V` uses HSV value). 95 % CI = OLS prediction interval.
- **three channels:** C_c = a_c + b_c d for each of R, G, B. A new flake's d is the weighted least-squares inverse across channels, weighted by each channel's scatter and the line's uncertainty at d. 95 % CI from the resulting standard error with t(n-2). Channels are treated as independent.

`model.py` prints leave-one-out RMSE and CI coverage for each fitted model. In the `--predict` output the thickness column is filled by the intensity model (or the three-channel model if only that one is fitted); every fitted model also gets its own height and CI columns.
