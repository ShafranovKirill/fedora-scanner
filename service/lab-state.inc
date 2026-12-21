/* Included in file_storage.c. Only fprintd owns the enrollment and its cache. */
#define LAB_TYPE G_VARIANT_TYPE("(sbtuuuaay)")
#define LAB_VIEW_LIMIT 30
#define LAB_VIEW_BYTES 2700024u
#define LAB_MAX_BYTES (LAB_VIEW_LIMIT * LAB_VIEW_BYTES + 4096u)
typedef struct {
  char *path, *key;
  gboolean enabled, valid;
  guint64 last;
  guint successes, updates, preferred;
  GVariant *views;
} LabState;

static void lab_free (LabState *s)
{
  g_free (s->key);
  g_free (s->path);
  g_variant_unref (s->views);
  g_free (s);
}

static LabState *lab_read (FpPrint *print)
{
  if (g_strcmp0 (fp_print_get_driver (print), "fpc_a921") != 0)
    return NULL;
  LabState *s = g_object_get_data (G_OBJECT (print), "lab-state");
  if (s) return s;
  g_autoptr(GVariant) base = NULL;
  g_object_get (print, "fpi-data", &base, NULL);
  if (!base || !g_variant_is_of_type (base, G_VARIANT_TYPE ("aay")) ||
      !g_variant_n_children (base)) return NULL;
  g_autofree char *dir = file_storage_get_basestore_for_username (fp_print_get_username (print));
  g_autofree char *path = __get_path_to_print (fp_print_get_driver (print),
      fp_print_get_device_id (print), fp_print_get_finger (print), dir);
  s = g_new0 (LabState, 1);
  g_object_set_data_full (G_OBJECT (print), "lab-state", s, (GDestroyNotify) lab_free);
  s->path = g_strconcat (path, ".lab", NULL);
  s->key = g_compute_checksum_for_data (G_CHECKSUM_SHA256, g_variant_get_data (base),
                                        g_variant_get_size (base));
  s->views = g_variant_ref_sink (g_variant_new_array (G_VARIANT_TYPE ("ay"), NULL, 0));
  s->enabled = TRUE;
  s->valid = TRUE;
  GStatBuf st;
  if (g_stat (s->path, &st) < 0 && errno == ENOENT) return s;
  s->valid = FALSE;
  g_autofree char *buf = NULL;
  gsize len = 0;
  if (g_stat (s->path, &st) || !S_ISREG (st.st_mode) || st.st_size > LAB_MAX_BYTES ||
      (st.st_mode & 0077) || st.st_uid != geteuid () ||
      !g_file_get_contents (s->path, &buf, &len, NULL) || !len || len > LAB_MAX_BYTES)
    return s;
  g_autoptr(GBytes) bytes = g_bytes_new_take (g_steal_pointer (&buf), len);
  g_autoptr(GVariant) saved = g_variant_new_from_bytes (LAB_TYPE, bytes, FALSE);
  if (!g_variant_is_normal_form (saved)) return s;
  const char *key;
  g_autoptr(GVariant) views = NULL;
  g_variant_get (saved, "(&sbtuuu@aay)", &key, &s->enabled, &s->last,
                 &s->successes, &s->updates, &s->preferred, &views);
  if (!g_str_equal (key, s->key) || g_variant_n_children (views) > LAB_VIEW_LIMIT ||
      s->preferred >= g_variant_n_children (base)) return s;
  for (gsize i = 0; i < g_variant_n_children (views); i++)
    {
      g_autoptr(GVariant) child = g_variant_get_child_value (views, i);
      if (!g_variant_get_size (child) || g_variant_get_size (child) > LAB_VIEW_BYTES)
        return s;
    }
  g_variant_unref (s->views);
  s->views = g_steal_pointer (&views);
  s->valid = TRUE;
  return s;
}

static gboolean lab_write (LabState *s)
{
  g_autoptr(GVariant) data = g_variant_ref_sink (g_variant_new ("(sbtuuu@aay)",
      s->key, s->enabled, s->last, s->successes, s->updates, s->preferred, s->views));
  return g_variant_get_size (data) <= LAB_MAX_BYTES &&
      g_file_set_contents_full (s->path, g_variant_get_data (data), g_variant_get_size (data),
                                G_FILE_SET_CONTENTS_CONSISTENT, 0600, NULL);
}

void lab_prepare (FpPrint *print)
{
  LabState *s = lab_read (print);
  if (!s || !s->valid || !s->enabled) return;
  g_object_set_data (G_OBJECT (print), "lab-views", s->views);
  g_object_set_data (G_OBJECT (print), "lab-first", GUINT_TO_POINTER (s->preferred));
}

void lab_commit (FpPrint *print)
{
  LabState *s = g_object_get_data (G_OBJECT (print), "lab-state");
  if (!s || !s->valid || !s->enabled) return;
  guint rank = GPOINTER_TO_UINT (g_object_get_data (G_OBJECT (print), "lab-rank"));
  if (!rank) return;
  s->preferred = rank - 1;
  s->successes++;
  GBytes *candidate = g_object_get_data (G_OBJECT (print), "lab-candidate");
  if (candidate && g_bytes_get_size (candidate) && g_bytes_get_size (candidate) <= LAB_VIEW_BYTES)
    {
      GVariantBuilder b;
      g_variant_builder_init (&b, G_VARIANT_TYPE ("aay"));
      gsize count = g_variant_n_children (s->views);
      for (gsize i = count == LAB_VIEW_LIMIT ? 1 : 0; i < count; i++)
        {
          g_autoptr(GVariant) child = g_variant_get_child_value (s->views, i);
          g_variant_builder_add_value (&b, child);
        }
      g_variant_builder_add_value (&b, g_variant_new_from_bytes (G_VARIANT_TYPE ("ay"), candidate, TRUE));
      g_variant_unref (s->views);
      s->views = g_variant_ref_sink (g_variant_builder_end (&b));
      s->last = g_get_real_time () / G_USEC_PER_SEC;
      s->updates++;
    }
  if (!lab_write (s)) g_warning ("Scanner Lab: cannot persist learning state");
}

gboolean lab_manage (FpPrint *print, const char *action, GDBusMethodInvocation *request)
{
  LabState *s = lab_read (print);
  if (!s) return FALSE;
  if (g_str_equal (action, "LabReset"))
    {
      s->successes = s->updates = s->preferred = 0;
      s->last = 0;
      if (!s->valid) s->enabled = FALSE;
      s->valid = TRUE;
      g_variant_unref (s->views);
      s->views = g_variant_ref_sink (g_variant_new_array (G_VARIANT_TYPE ("ay"), NULL, 0));
    }
  if (!s->valid) return FALSE;
  if (g_str_equal (action, "LabPause")) s->enabled = FALSE;
  if (g_str_equal (action, "LabResume")) s->enabled = TRUE;
  if (!g_str_equal (action, "LabStatus") && !lab_write (s)) return FALSE;
  g_dbus_method_invocation_return_value (request, g_variant_new ("(buuut)",
      s->enabled, (guint) g_variant_n_children (s->views), s->successes, s->updates, s->last));
  return TRUE;
}
