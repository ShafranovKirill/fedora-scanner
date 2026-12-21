/* Included only in the A921 driver. No user-controlled thresholds. */
static gint
lab_score (GVariant *gallery, guint index, FpiCustomFeatures *scan)
{
  g_autoptr(GVariant) child = g_variant_get_child_value (gallery, index);
  g_autoptr(GBytes) bytes = g_variant_get_data_as_bytes (child);
  FpiCustomFeatures *sample = fpi_custom_features_deserialize (bytes);
  if (!sample) return 0;
  gint score = fpi_custom_match (sample, scan);
  fpi_custom_features_free (sample);
  return score;
}

static gint
lab_match (FpPrint *print, GVariant *base, GVariant *views,
           FpiCustomFeatures *scan, gint threshold)
{
  guint n = g_variant_n_children (base);
  if (!n || n > 100) return 0;
  guint first = GPOINTER_TO_UINT (g_object_get_data (G_OBJECT (print), "lab-first"));
  if (first >= n) first = 0;
  guint best_index = first, support = 0;
  gint best = 0;
  g_object_set_data (G_OBJECT (print), "lab-candidate", NULL);
  g_object_set_data (G_OBJECT (print), "lab-rank", NULL);
  g_object_set_data (G_OBJECT (print), "lab-retry", NULL);
  for (guint i = 0; i < n; i++)
    {
      guint idx = (first + i) % n;
      gint score = lab_score (base, idx, scan);
      if (score > best) { best = score; best_index = idx; }
      if (score >= threshold) support++;
      if (best >= 30 || (support >= 2 && best >= threshold + 5)) break;
    }
  /* A learned view may prompt a fresh scan. Only the original enrollment
   * can authorize, even when a learned view matches perfectly. */
  if (best >= threshold)
    g_object_set_data (G_OBJECT (print), "lab-rank", GUINT_TO_POINTER (best_index + 1));
  gboolean candidate = support >= 2 && best >= threshold + 5 && best < 30;
  gboolean near = best == threshold - 1 &&
                  !g_object_get_data (G_OBJECT (print), "lab-retried");
  if (candidate || near)
    {
      for (guint i = 0; i < g_variant_n_children (views); i++)
        {
          gint extra = lab_score (views, i, scan);
          if (near && extra >= threshold + 5)
            {
              g_object_set_data (G_OBJECT (print), "lab-retry", GINT_TO_POINTER (1));
              g_object_set_data (G_OBJECT (print), "lab-retried", GINT_TO_POINTER (1));
              break;
            }
          if (extra >= 30) return best;
        }
      if (candidate)
        {
          GBytes *bytes = fpi_custom_features_serialize (scan);
          if (bytes)
            g_object_set_data_full (G_OBJECT (print), "lab-candidate", bytes,
                                    (GDestroyNotify) g_bytes_unref);
        }
    }
  return best;
}
