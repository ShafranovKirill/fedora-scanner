/* Test the same scoring policy as the driver with deterministic inputs. */
#include <glib-object.h>
typedef GObject FpPrint;
typedef guint8 FpiCustomFeatures;
static guint calls;
static guint8 scores[256];
static FpiCustomFeatures *fpi_custom_features_deserialize (GBytes *b)
{ return (guint8 *)g_bytes_get_data (b, NULL); }
static void fpi_custom_features_free (guint8 *p) {}
static int fpi_custom_match (guint8 *a, guint8 *b) {calls++; return scores[*a];}
static GBytes *fpi_custom_features_serialize (guint8 *p) {return g_bytes_new (p,1);}
#include "lab-match.inc"
static GVariant *gallery (guint8 start, guint8 n)
{
  GVariantBuilder b;
  g_variant_builder_init (&b, G_VARIANT_TYPE ("aay"));
  for (guint8 i=start;i<start+n;i++)
    g_variant_builder_add_value (&b,g_variant_new_fixed_array(G_VARIANT_TYPE_BYTE,&i,1,1));
  return g_variant_ref_sink (g_variant_builder_end (&b));
}
int main (void)
{
  g_autoptr(GObject) p = g_object_new (G_TYPE_OBJECT,NULL);
  g_autoptr(GVariant) base=gallery(0,30);
  g_autoptr(GVariant) views=gallery(30,30);
  guint8 finger=99;
#define SCAN() lab_match(p,base,views,&finger,10)
  scores[59]=55;
  g_assert_cmpint(SCAN(),==,0);
  scores[0]=9;
  g_assert_cmpint(SCAN(),==,9);
  g_assert_nonnull(g_object_get_data(p,"lab-retry"));
  g_assert_cmpint(SCAN(),==,9);
  g_assert_null(g_object_get_data(p,"lab-retry"));
  g_assert_null(g_object_get_data(p,"lab-candidate"));
  scores[0]=16;
  scores[59]=0;
  g_assert_cmpint(SCAN(),==,16);
  g_assert_null(g_object_get_data(p,"lab-candidate"));
  scores[1]=11;
  g_assert_cmpint(SCAN(),==,16);
  g_assert_nonnull(g_object_get_data(p,"lab-candidate"));
  scores[31]=31;
  g_assert_cmpint(SCAN(),==,16);
  g_assert_null(g_object_get_data(p,"lab-candidate"));
  scores[19]=32;
  g_object_set_data(p,"lab-first",GUINT_TO_POINTER(19));
  calls=0;
  g_assert_cmpint(SCAN(),==,32);
  g_assert_cmpuint(calls,==,1);
  /* Property: extra samples never change whether the base threshold is met. */
  g_random_set_seed(82);
  for(int round=0; round<10000; round++) {
    int wanted=0;
    for(int i=0;i<60;i++){
      scores[i]=g_random_int_range(0, i<30 ? (round%2 ? 10 : 41): 90);
      if(i<30 && scores[i]>=10) wanted=1;
    }
    g_assert_cmpint(SCAN()>=10,==,wanted);
  }
  g_print("10000 base-decision comparisons and 7 learning cases passed\n");
}
