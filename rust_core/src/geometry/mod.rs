pub mod bubble_layout;
pub mod primitives;
pub mod typesetting;

use pyo3::prelude::*;

pub fn register(module: &Bound<'_, PyModule>) -> PyResult<()> {
    // Batch 2A: Geometry primitives
    module.add_function(wrap_pyfunction!(primitives::clamp_rect, module)?)?;
    module.add_function(wrap_pyfunction!(primitives::rect_distance, module)?)?;
    module.add_function(wrap_pyfunction!(primitives::axis_overlap_ratio, module)?)?;
    module.add_function(wrap_pyfunction!(primitives::rects_should_merge, module)?)?;
    module.add_function(wrap_pyfunction!(primitives::cluster_text_boxes, module)?)?;
    module.add_function(wrap_pyfunction!(primitives::dedupe_region_indices, module)?)?;
    module.add_function(wrap_pyfunction!(primitives::sort_reading_order_indices, module)?)?;
    module.add_function(wrap_pyfunction!(primitives::polygon_bounding_rect, module)?)?;
    module.add_function(wrap_pyfunction!(primitives::transform_polygon_delta, module)?)?;
    module.add_function(wrap_pyfunction!(primitives::transform_polygon_scale, module)?)?;

    // Batch 2B: Bubble layout
    module.add_function(wrap_pyfunction!(bubble_layout::anchor_bubble_rect, module)?)?;
    module.add_function(wrap_pyfunction!(bubble_layout::partition_bubble_rects, module)?)?;
    module.add_function(wrap_pyfunction!(bubble_layout::finalize_bubble_rect, module)?)?;
    module.add_function(wrap_pyfunction!(bubble_layout::split_extended_bubble_rects, module)?)?;

    // Batch 2C: Typesetting calculation
    module.add_function(wrap_pyfunction!(typesetting::compute_usable_text_box, module)?)?;
    module.add_function(wrap_pyfunction!(typesetting::compute_auto_font_bounds, module)?)?;
    module.add_function(wrap_pyfunction!(typesetting::compute_full_page_typography_limits, module)?)?;
    module.add_function(wrap_pyfunction!(typesetting::compute_density_expansion_targets, module)?)?;
    module.add_function(wrap_pyfunction!(typesetting::check_rect_collisions, module)?)?;
    module.add_function(wrap_pyfunction!(typesetting::check_text_overflow, module)?)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::bubble_layout::{anchor_bubble_rect, finalize_bubble_rect, partition_bubble_rects, split_extended_bubble_rects};
    use super::primitives::{
        cluster_text_boxes, dedupe_region_indices, polygon_bounding_rect, qround,
        sort_reading_order_indices, Rect,
    };
    use super::typesetting::{
        check_rect_collisions, check_text_overflow, compute_auto_font_bounds,
        compute_density_expansion_targets, compute_full_page_typography_limits,
        compute_usable_text_box,
    };

    #[test]
    fn qt_rect_center_and_bounds() {
        let r = Rect::from_tuple((0, 0, 10, 10));
        assert_eq!((r.right(), r.bottom()), (9, 9));
        assert_eq!(r.center(), (4, 4));
        let neg = Rect::from_tuple((-5, -5, 4, 4));
        assert_eq!((neg.right(), neg.bottom()), (-2, -2));
        assert_eq!(neg.center(), (-3, -3));
        assert!(Rect::from_tuple((0, 0, 0, 10)).is_empty());
        assert_eq!(qround(1.5), 2);
        assert_eq!(qround(-1.5), -1);
        assert_eq!(qround(-4.5), -4);
        assert_eq!(qround(4.5), 5);
    }

    #[test]
    fn anchor_joined_lobe_cases_match_qt() {
        let cases = [
            ((595, 775, 173, 93), (723, 799, 25, 46)),
            ((111, 152, 181, 107), (240, 176, 25, 69)),
            ((403, 645, 117, 91), (477, 672, 20, 36)),
            ((20, 10, 100, 160), (50, 40, 40, 20)),
        ];
        for (layout, source) in cases {
            let box_t = anchor_bubble_rect(layout, source);
            let lr = Rect::from_tuple(layout);
            let br = Rect::from_tuple(box_t);
            let sr = Rect::from_tuple(source);
            assert!(lr.contains_rect(br));
            assert!(br.contains_rect(sr));
            let (bcx, bcy) = br.center();
            let (scx, scy) = sr.center();
            assert!((bcx - scx).abs() + (bcy - scy).abs() <= 12);
            assert_eq!(box_t, anchor_bubble_rect(box_t, source));
        }

        // Faded joined bubble (partial overlap with negative/positive delta * 1.5).
        let faded = anchor_bubble_rect((290, 108, 230, 186), (387, 163, 93, 134));
        let lr = Rect::from_tuple((290, 108, 230, 186));
        let fr = Rect::from_tuple(faded);
        let sr = Rect::from_tuple((387, 163, 93, 134));
        assert!(lr.contains_rect(fr));
        assert!(fr.contains_rect(sr.intersected(lr)));
    }

    #[test]
    fn partition_finalize_and_split() {
        let res = partition_bubble_rects(
            vec![(20, 20, 20, 30), (80, 20, 20, 30)],
            vec![(0, 0, 120, 80)],
            vec![(0, 0, 120, 80)],
        );
        assert_eq!(res.len(), 2);
        assert!(res[0].1 && res[1].1);
        assert_eq!(res[0].0, (0, 0, 59, 80));
        assert_eq!(res[1].0, (59, 0, 60, 80));

        let fin = finalize_bubble_rect((10, 10, 100, 100), (30, 30, 20, 20), 836, 1200);
        assert_eq!(fin, (15, 15, 90, 90));

        let split = split_extended_bubble_rects(vec![(0, 0, 300, 100), (0, 0, 50, 50)], 2.5);
        assert_eq!(split.len(), 3);
        assert!(split[0].2 && split[1].2 && !split[2].2);
    }

    #[test]
    fn dedupe_cluster_sort_and_poly_bbox() {
        let kept = dedupe_region_indices(
            vec![(0, 0, 100, 100), (5, 5, 90, 90), (200, 200, 40, 40)],
            None,
            0.6,
        )
        .unwrap();
        assert_eq!(kept, vec![0, 2]);

        let kept_conf = dedupe_region_indices(
            vec![(0, 0, 100, 100), (5, 5, 40, 40)],
            Some(vec![0.4, 0.9]),
            0.6,
        )
        .unwrap();
        assert_eq!(kept_conf, vec![1]);

        let clusters = cluster_text_boxes(vec![(10, 10, 20, 20), (15, 15, 20, 20)], 800, 1200, false);
        assert_eq!(clusters.len(), 1);
        assert_eq!(clusters[0].1, vec![0, 1]);

        let sorted = sort_reading_order_indices(vec![(10, 10, 20, 20), (100, 15, 20, 20), (50, 100, 20, 20)], 80);
        assert_eq!(sorted, vec![1, 0, 2]);

        assert_eq!(polygon_bounding_rect(vec![]), (0, 0, 0, 0));
        assert_eq!(polygon_bounding_rect(vec![(10, 20), (30, 50)]), (10, 20, 21, 31));
    }

    #[test]
    fn typesetting_helpers() {
        let (uw, uh) = compute_usable_text_box((0.0, 0.0, 100.0, 100.0), (5.0, 5.0, 5.0, 5.0), 0.84, 20);
        assert!(uw > 70.0 && uw < 90.0);
        assert!((uw - uh).abs() < 1e-9);

        let (eff_min, eff_max, wt, wdt, ht) = compute_auto_font_bounds(100.0, 100.0, 20, 7.0, 64.0);
        assert_eq!(eff_min, 7.0);
        assert!(eff_max > 18.0);
        assert_eq!((wt, wdt, ht), (1.02, 1.03, 1.0));

        let (readable, max_pt, margins) = compute_full_page_typography_limits(836.0, 100.0, 140, 160, true, (0, 0, 0, 0));
        assert!(readable > 12.0 && max_pt > readable);
        assert_eq!(margins, (7, 7, 7, 7));

        let (target, min_w, ideal_area) = compute_density_expansion_targets(25, 10);
        assert_eq!(target, 12.0);
        assert!(min_w > 100 && ideal_area > 1000.0);

        assert_eq!(check_rect_collisions(vec![(0, 0, 10, 10), (11, 0, 10, 10)], 0), vec![]);
        assert_eq!(check_rect_collisions(vec![(0, 0, 10, 10), (11, 0, 10, 10)], 1), vec![(0, 1)]);
        assert!(check_text_overflow(102.0, 50.0, 100.0, 80.0, 1.0));
        assert!(!check_text_overflow(101.0, 80.0, 100.0, 80.0, 1.0));
    }
}
