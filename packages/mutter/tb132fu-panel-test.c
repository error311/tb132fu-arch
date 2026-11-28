/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "backends/native/meta-kms-tb132fu.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

int main(void)
{
  MetaKmsTb132fuCtm packed;
  uint64_t matrix[9] = { 0 };
  drmModeModeInfo mode = {
    .clock = 248559, .hdisplay = 2560, .hsync_start = 2592,
    .hsync_end = 2604, .htotal = 2642, .vdisplay = 1536,
    .vsync_start = 1552, .vsync_end = 1556, .vtotal = 1568,
  };

  assert(sizeof packed == 60);
  assert(meta_kms_tb132fu_pack_ctm(NULL, &packed));
  for (unsigned int i = 0; i < 9; i++)
    assert(packed.coefficients[i] == (i % 4 == 0 ? 1024 : 0));
  assert(packed.hw_id == 0 && packed.offsets[0] == 0 && packed.offsets[1] == 0 &&
         packed.offsets[2] == 0 && packed.final_backlight == 0 && packed.silky_brightness == 0);
  matrix[0] = UINT64_C(1) << 32;
  matrix[4] = UINT64_C(1) << 31;
  matrix[8] = UINT64_C(1) << 30;
  assert(meta_kms_tb132fu_pack_ctm(matrix, &packed));
  assert(packed.coefficients[0] == 1024 && packed.coefficients[4] == 512 &&
         packed.coefficients[8] == 256);
  matrix[1] = (UINT64_C(1) << 63) | (UINT64_C(1) << 31);
  assert(meta_kms_tb132fu_pack_ctm(matrix, &packed));
  assert(packed.coefficients[1] == 0xe00); /* -0.5, signed fitted 12-bit. */
  matrix[1] = (UINT64_C(1) << 63) | (UINT64_C(2) << 32);
  assert(meta_kms_tb132fu_pack_ctm(matrix, &packed));
  assert(packed.coefficients[1] == 0x800); /* Exact minimum -2.0. */
  matrix[1] = UINT64_C(2) << 32;
  memset(&packed, 0x5a, sizeof packed);
  assert(!meta_kms_tb132fu_pack_ctm(matrix, &packed));
  assert(packed.hw_id == 0x5a5a5a5a); /* Rejection has no partial publication. */
  assert(!meta_kms_tb132fu_pack_ctm(matrix, NULL));

  assert(meta_kms_tb132fu_panel_mode(&mode) == 0);
  mode.clock = 497119;
  assert(meta_kms_tb132fu_panel_mode(&mode) == 1);
  mode.clock++;
  assert(meta_kms_tb132fu_panel_mode(&mode) == -1);
  mode.clock = 497119; mode.flags = DRM_MODE_FLAG_INTERLACE;
  assert(meta_kms_tb132fu_panel_mode(&mode) == -1);
  mode.flags = 0; mode.vtotal++;
  assert(meta_kms_tb132fu_panel_mode(&mode) == -1);
  assert(meta_kms_tb132fu_panel_mode(NULL) == -1);
  puts("PASS: fitted mode rejection, CCORR60-byte ABI, identity/temperature/sign/range and atomic publication");
}
