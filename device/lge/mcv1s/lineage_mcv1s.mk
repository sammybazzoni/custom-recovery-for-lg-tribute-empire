$(call inherit-product, $(SRC_TARGET_DIR)/product/full_base.mk)
$(call inherit-product, vendor/lineage/config/common_mini_phone.mk)
# No kernel is built here (pack.py adds the stock one), and without a kernel the
# build system leaves out all recovery targets unless this is set.
PRODUCT_BUILD_RECOVERY_IMAGE := true

PRODUCT_DEVICE := mcv1s
PRODUCT_NAME := lineage_mcv1s
PRODUCT_BRAND := lge
PRODUCT_MODEL := LM-X220PM
PRODUCT_MANUFACTURER := LGE
PRODUCT_SHIPPING_API_LEVEL := 27
TARGET_SCREEN_WIDTH := 720
TARGET_SCREEN_HEIGHT := 1280
