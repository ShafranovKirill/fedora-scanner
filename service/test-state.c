#include "file_storage.c"
int main(void)
{
  g_autoptr(FpContext) ctx = fp_context_new();
  GPtrArray *devs = fp_context_get_devices(ctx);
  g_assert_cmpuint(devs->len,==,1);
  FpDevice *dev = g_ptr_array_index(devs,0);
  g_assert_cmpint(fp_device_get_nr_enroll_stages(dev),==,30);
  g_autoptr(FpPrint) profile = fp_print_new(dev);
  fp_print_set_username(profile,"tester");
  fp_print_set_finger(profile,FP_FINGER_RIGHT_THUMB);
  GVariantBuilder b;
  g_variant_builder_init(&b,G_VARIANT_TYPE("aay"));
  for(guint8 i=0;i<20;i++)
    g_variant_builder_add_value(&b,g_variant_new_fixed_array(G_VARIANT_TYPE_BYTE,&i,1,1));
  g_object_set(profile,"fpi-type",1,"fpi-data",g_variant_builder_end(&b),NULL);
  g_autofree char *dir=g_dir_make_tmp("lab-test-XXXXXX",NULL);
  g_assert_nonnull(dir);
  g_setenv("STATE_DIRECTORY",dir,TRUE);
  g_assert_cmpint(file_storage_print_data_save(profile),==,0);
  for(guint8 i=1;i<=32;i++)
    {
      g_autoptr(FpPrint) fp=NULL;
      g_assert_cmpint(file_storage_print_data_load(dev,FP_FINGER_RIGHT_THUMB,"tester",&fp),==,0);
      lab_prepare(fp);
      g_object_set_data(G_OBJECT(fp),"lab-rank",GUINT_TO_POINTER(5));
      g_object_set_data_full(G_OBJECT(fp),"lab-candidate",g_bytes_new(&i,1),(GDestroyNotify)g_bytes_unref);
      lab_commit(fp);
    }
  LabState *s=lab_read(profile);
  g_assert_true(s->valid);
  g_assert_cmpuint(s->successes,==,32);
  g_assert_cmpuint(s->preferred,==,4);
  g_assert_cmpuint(g_variant_n_children(s->views),==,30);
  for(int i=0;i<30;i++){
    g_autoptr(GVariant) child=g_variant_get_child_value(s->views,i);
    g_assert_cmpint(*(guint8*)g_variant_get_data(child),==,i+3);
  }
  g_autofree char *path=g_strdup(s->path);
  g_assert_true(g_file_set_contents(path,"bad",3,NULL));
  g_object_set_data(G_OBJECT(profile),"lab-state",NULL);
  g_assert_false(lab_read(profile)->valid);
  g_assert_cmpint(file_storage_print_data_delete(dev,FP_FINGER_RIGHT_THUMB,"tester"),==,0);
  g_assert_false(g_file_test(path,G_FILE_TEST_EXISTS));
  g_rmdir(dir);
  g_print("Real FPrint serialization, atomic cache, rotation, corruption and deletion passed\n");
}
