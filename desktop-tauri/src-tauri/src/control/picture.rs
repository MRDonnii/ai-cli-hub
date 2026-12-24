//! A picture of the screen on its way to the hub.

use image::codecs::jpeg::JpegEncoder;
use image::imageops::{resize, FilterType};
use image::RgbImage;

use super::rules::fit;

/// As a JPEG, because a PNG of a photo would be many times larger.
pub fn small_jpeg(full: RgbImage) -> Result<(Vec<u8>, u32, u32), String> {
    let (w, h) = fit(full.width(), full.height());
    let small = if (w, h) == full.dimensions() { full } else { resize(&full, w, h, FilterType::Triangle) };
    let mut out = Vec::new();
    small.write_with_encoder(JpegEncoder::new_with_quality(&mut out, 85)).map_err(|e| format!("Billedet kunne ikke gemmes: {e}"))?;
    Ok((out, w, h))
}

pub fn base64(bytes: &[u8]) -> String {
    const LETTERS: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::with_capacity(bytes.len().div_ceil(3) * 4);
    for part in bytes.chunks(3) {
        let n = part.iter().fold(0u32, |n, b| n << 8 | u32::from(*b)) << (8 * (3 - part.len()));
        for i in 0..4 {
            out.push(if i <= part.len() { LETTERS[(n >> (18 - 6 * i) & 63) as usize] as char } else { '=' });
        }
    }
    out
}

#[cfg(test)]
mod tests {
    #[test]
    fn base64_matches_the_standard() {
        for (from, to) in [("", ""), ("f", "Zg=="), ("fo", "Zm8="), ("foo", "Zm9v"), ("foob", "Zm9vYg=="), ("\u{f8}l", "w7hs")] {
            assert_eq!(super::base64(from.as_bytes()), to);
        }
    }

    #[test]
    fn a_large_screen_is_made_smaller() {
        let (jpeg, w, h) = super::small_jpeg(image::RgbImage::new(3024, 1964)).unwrap();
        assert_eq!((w, h), (1568, 1018));
        assert_eq!(image::load_from_memory(&jpeg).unwrap().to_rgb8().dimensions(), (w, h));
    }
}
