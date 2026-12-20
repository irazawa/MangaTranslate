pub mod buffer;
pub mod inpaint_prep;
pub mod mask;

use pyo3::prelude::*;

pub fn register(module: &Bound<'_, PyModule>) -> PyResult<()> {
    // Batch 3A: Image buffer & conversion
    module.add_function(wrap_pyfunction!(buffer::bgr_to_gray_into, module)?)?;
    module.add_function(wrap_pyfunction!(buffer::bgr_to_rgb_into, module)?)?;
    module.add_function(wrap_pyfunction!(buffer::crop_roi_u8_into, module)?)?;
    module.add_function(wrap_pyfunction!(buffer::clamp_expanded_rect_to_bubble_lobe, module)?)?;

    // Batch 3B: Mask generation & morphology
    module.add_function(wrap_pyfunction!(mask::safe_bubble_interior_into, module)?)?;
    module.add_function(wrap_pyfunction!(mask::find_enclosed_mask_holes_into, module)?)?;
    module.add_function(wrap_pyfunction!(mask::score_text_block, module)?)?;
    module.add_function(wrap_pyfunction!(mask::build_text_pixel_mask_into, module)?)?;

    // Batch 3C: Inpainting preparation
    module.add_function(wrap_pyfunction!(inpaint_prep::extract_page_inpaint_rois, module)?)?;
    module.add_function(wrap_pyfunction!(inpaint_prep::boxes_from_mask, module)?)?;
    module.add_function(wrap_pyfunction!(inpaint_prep::merge_boxes_into_rois, module)?)?;
    module.add_function(wrap_pyfunction!(inpaint_prep::pad_img_to_modulo_into, module)?)?;
    module.add_function(wrap_pyfunction!(inpaint_prep::blend_inpainted_roi_into, module)?)?;
    module.add_function(wrap_pyfunction!(inpaint_prep::composite_unmasked_into, module)?)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::buffer::bgr_to_gray_into_slice;
    use super::inpaint_prep::{
        boxes_from_mask_inner, composite_unmasked_into_slice, extract_page_inpaint_rois_inner,
        merge_boxes_into_rois_inner, pad_symmetric_into_slice,
    };
    use super::mask::{
        build_text_pixel_mask_zero_copy, dilate_ellipse, dilate_rect, ellipse_radii,
        erode_ellipse_bits, find_enclosed_mask_holes_into_slice, hist_median_u8,
        hist_quantiles_25_50_75, safe_bubble_interior_inner, BitGrid, RleComponents,
    };

    #[test]
    fn bgr_to_gray_and_quantiles() {
        let bgr = vec![0u8, 0, 0, 255, 255, 255, 255, 0, 0, 0, 255, 0, 0, 0, 255];
        let mut g = vec![0u8; 5];
        bgr_to_gray_into_slice(&bgr, &mut g);
        assert_eq!(g, vec![0, 255, 29, 150, 76]);

        let mut hist = [0usize; 256];
        for v in [10usize, 20, 30, 40] {
            hist[v] = 1;
        }
        let (q25, q50, q75) = hist_quantiles_25_50_75(&hist, 4);
        assert!((q25 - 17.5).abs() < 1e-12);
        assert!((q50 - 25.0).abs() < 1e-12);
        assert!((q75 - 32.5).abs() < 1e-12);
        assert_eq!(hist_median_u8(&hist, 4), 25);
    }

    #[test]
    fn bitgrid_morphology_matches_naive_across_word_boundaries() {
        for &w in &[1usize, 63, 64, 65, 129] {
            let h = 23usize;
            let mut src = vec![0u8; w * h];
            for y in 0..h {
                for x in 0..w {
                    if (x * 13 + y * 7) % 19 == 0 || (x > 2 && x + 2 < w && y > 4 && y + 4 < h && (x * y) % 5 == 0) {
                        src[y * w + x] = 255;
                    }
                }
            }
            for &k in &[3usize, 5, 9, 15] {
                let radii = ellipse_radii(k);
                let got_d = dilate_ellipse(&src, w, h, k, 255);
                let mut ref_d = vec![0u8; w * h];
                for y in 0..h {
                    for x in 0..w {
                        let mut hit = false;
                        'outer: for &(dy, r) in &radii {
                            let ny = y as i32 + dy;
                            if ny < 0 || ny >= h as i32 {
                                continue;
                            }
                            let nx0 = 0.max(x as i32 - r as i32) as usize;
                            let nx1 = (w as i32 - 1).min(x as i32 + r as i32) as usize;
                            for nx in nx0..=nx1 {
                                if src[ny as usize * w + nx] > 0 {
                                    hit = true;
                                    break 'outer;
                                }
                            }
                        }
                        if hit {
                            ref_d[y * w + x] = 255;
                        }
                    }
                }
                assert_eq!(got_d, ref_d, "dilate mismatch w={w} k={k}");

                let got_e = erode_ellipse_bits(&BitGrid::from_bytes(&src, w, h), k).to_bytes_with(255);
                let mut ref_e = vec![0u8; w * h];
                for y in 0..h {
                    for x in 0..w {
                        let mut ok = true;
                        'outer_e: for &(dy, r) in &radii {
                            let ny = y as i32 + dy;
                            if ny < 0 || ny >= h as i32 {
                                ok = false;
                                break;
                            }
                            let raw_l = x as i32 - r as i32;
                            let raw_r = x as i32 + r as i32;
                            if raw_l < 0 || raw_r >= w as i32 {
                                ok = false;
                                break;
                            }
                            for nx in raw_l as usize..=raw_r as usize {
                                if src[ny as usize * w + nx] == 0 {
                                    ok = false;
                                    break 'outer_e;
                                }
                            }
                        }
                        if ok {
                            ref_e[y * w + x] = 255;
                        }
                    }
                }
                assert_eq!(got_e, ref_e, "erode mismatch w={w} k={k}");
            }
        }
        let d_r = dilate_rect(&[0, 0, 0, 0, 1, 0, 0, 0, 0], 3, 3, 3);
        assert_eq!(d_r, vec![255; 9]);
    }

    #[test]
    fn rle_components_and_holes() {
        let mut grid = vec![0u8; 20 * 20];
        for i in 4..=15 {
            grid[4 * 20 + i] = 1;
            grid[15 * 20 + i] = 1;
            grid[i * 20 + 4] = 1;
            grid[i * 20 + 15] = 1;
        }
        let comps = RleComponents::from_bytes(&grid, 20, 20);
        assert_eq!(comps.num_labels, 2);
        assert_eq!(comps.stats[1][4], 44);

        let mut holes = vec![0u8; 20 * 20];
        let any = find_enclosed_mask_holes_into_slice(&grid, &mut holes, 20, 20);
        assert!(any);
        assert_eq!(holes[10 * 20 + 10], 255);
        assert_eq!(holes[0], 0);
    }

    #[test]
    fn bold_kanji_safe_interior_and_mask() {
        let (w, h) = (200usize, 200usize);
        let mut bgr = vec![24u8; w * h * 3];
        for y in 0..h {
            for x in 0..w {
                let dx = (x as f64 - 100.0) / 70.0;
                let dy = (y as f64 - 100.0) / 75.0;
                let d = dx * dx + dy * dy;
                if d <= 0.90 {
                    let base = (y * w + x) * 3;
                    bgr[base..base + 3].copy_from_slice(&[255, 255, 255]);
                } else if d <= 1.0 {
                    let base = (y * w + x) * 3;
                    bgr[base..base + 3].copy_from_slice(&[0, 0, 0]);
                }
            }
        }
        for y in 70..130 {
            for x in 88..112 {
                let base = (y * w + x) * 3;
                bgr[base..base + 3].copy_from_slice(&[0, 0, 0]);
            }
        }

        let mut zone = vec![0u8; w * h];
        for i in 0..w * h {
            if bgr[i * 3] == 255 {
                zone[i] = 1;
            }
        }
        let safe = safe_bubble_interior_inner(&zone, w, h);
        assert_eq!(safe[100 * w + 100], 255);
        assert_eq!(safe[10 * w + 10], 0);

        let mut mask = vec![0u8; w * h];
        let mut direct = vec![0u8; w * h * 3];
        let (direct_any, fallbacks) = build_text_pixel_mask_zero_copy(
            &bgr,
            &mut mask,
            &mut direct,
            h,
            w,
            &[(85, 68, 30, 64)],
            &[Some((40, 35, 120, 130))],
            5,
        );
        assert!(direct_any);
        assert!(fallbacks.is_empty());
        assert_eq!(mask.iter().filter(|&&v| v > 0).count(), 0);
        assert_eq!(&direct[(100 * w + 100) * 3..(100 * w + 100) * 3 + 3], &[255, 255, 255]);
        assert_eq!(&direct[(10 * w + 10) * 3..(10 * w + 10) * 3 + 3], &[24, 24, 24]);
    }

    #[test]
    fn inpaint_prep_rois_padding_and_composite() {
        let mut mask = vec![0u8; 400 * 400];
        for y in 50..70 {
            for x in 50..80 {
                mask[y * 400 + x] = 255;
            }
        }
        for y in 300..320 {
            for x in 300..320 {
                mask[y * 400 + x] = 255;
            }
        }
        assert_eq!(boxes_from_mask_inner(&mask, 400, 400).len(), 2);
        let rois = merge_boxes_into_rois_inner(&mask, 400, 400, 20, 40);
        assert_eq!(rois.len(), 2);
        let (nz, page_rois, area) = extract_page_inpaint_rois_inner(&mask, 400, 400, 16);
        assert_eq!(nz, 600 + 400);
        assert_eq!(page_rois.len(), 2);
        assert!(area > 0 && area < 400 * 400);

        let mut padded = vec![0u8; 25];
        pad_symmetric_into_slice(&[1, 2, 3, 4], &mut padded, 2, 2, 1, 5, 5);
        assert_eq!(padded[0..5], [1, 2, 2, 1, 1]);
        assert_eq!(padded[10..15], [3, 4, 4, 3, 3]);

        let mut out = vec![0u8; 6];
        composite_unmasked_into_slice(&[10, 20, 30, 40, 50, 60], &[0, 255], &[1, 2, 3, 7, 8, 9], &mut out);
        assert_eq!(out, vec![10, 20, 30, 7, 8, 9]);
    }
}
