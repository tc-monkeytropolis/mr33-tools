// SPDX-License-Identifier: GPL-2.0
/*
 * nand_partitions.c - Register missing MTD partitions on a Meraki MR33's
 * NAND device while running the diagnostic firmware.
 *
 * The diagnostic firmware's device tree only declares the ART partition,
 * leaving the rest of the NAND inaccessible to userspace. This module
 * registers the missing partitions at runtime.
 *
 * Notes on awkward bits:
 *
 *   1. In Linux 3.14 with CONFIG_MTD_PARTITIONED_MASTER unset (the default
 *      and what this kernel has), the master MTD is removed from the
 *      public mtd_table once partitions are registered. So
 *      get_mtd_device_nm("7980000.qcom,nand") never finds the master.
 *      Instead, we grab mtd0 (the existing ART partition), confirm it IS
 *      a partition, then reach through it to its master via the (private)
 *      struct mtd_part. We redefine that struct's layout locally - it
 *      must match drivers/mtd/mtdpart.c verbatim or we'll read garbage.
 *
 *   2. The build path is unusual: kbuild's generated module produces a
 *      .ko whose __this_module relocation offsets don't match what this
 *      vendor-patched kernel expects. The Makefile's `make` target
 *      runs graft_this_module.py to splice the donor module's
 *      .gnu.linkonce.this_module section into our build. See README.md.
 */

#include <linux/module.h>
#include <linux/kernel.h>
#include <linux/init.h>
#include <linux/slab.h>
#include <linux/string.h>
#include <linux/err.h>
#include <linux/list.h>
#include <linux/mtd/mtd.h>
#include <linux/mtd/partitions.h>

#define DRV_NAME "nand_partitions"

/*
 * struct mtd_part is private to drivers/mtd/mtdpart.c, so we redefine its
 * layout here. If the running kernel was built with a different layout for
 * this struct (extra fields, reordering) we'll read the wrong bytes for
 * `master` and either segfault or use a bogus pointer. Tested working on
 * the Meraki MR33 diagnostic firmware (Nov 30 2016 build, Linux 3.14.43).
 */
struct mtd_part_compat {
	struct mtd_info mtd;
	struct mtd_info *master;
	uint64_t offset;
	struct list_head list;
};

static struct mtd_info *parent_mtd;
static char *registered_names[16];
static int registered_count;

/*
 * Partition table for the MR33 NAND. ART (offset 0xb00000, size 0x80000)
 * is already declared by the device tree as mtd0, so we skip it. There's
 * also no usable u-boot-backup region on this hardware - mtd_add_partition
 * rejects it with -EINVAL during sysfs registration - so it's not listed.
 */
static const char part_names[][16] = {
	"sbl1",
	"mibib",
	"bootconfig",
	"qsee",
	"qsee_alt",
	"cdt",
	"cdt_alt",
	"ddrparams",
	"u-boot",
	"ubi",
};

static const u32 part_offsets[] = {
	0x000000, 0x100000, 0x200000, 0x300000, 0x400000,
	0x500000, 0x580000, 0x600000, 0x700000, 0xc00000,
};

static const u32 part_sizes[] = {
	0x100000, 0x100000, 0x100000, 0x100000, 0x100000,
	0x080000, 0x080000, 0x080000, 0x200000, 0x7000000,
};

#define NUM_PARTS ARRAY_SIZE(part_offsets)

static void remove_our_partitions(struct mtd_info *master)
{
	int i;

	/*
	 * Partition indices we registered are (1, 2, ..., registered_count)
	 * because mtd0 was taken by ART before we started. mtd_del_partition
	 * with a stale index returns -EINVAL, which is harmless here.
	 */
	for (i = 0; i < registered_count; i++)
		mtd_del_partition(master, i + 1);

	for (i = 0; i < registered_count; i++) {
		kfree(registered_names[i]);
		registered_names[i] = NULL;
	}
	registered_count = 0;
}

static int __init nand_partitions_init(void)
{
	struct mtd_info *part0;
	struct mtd_part_compat *mp;
	char *name_copy;
	int i, ret;

	part0 = get_mtd_device(NULL, 0);
	if (IS_ERR(part0)) {
		printk(KERN_ERR DRV_NAME ": no mtd0\n");
		return PTR_ERR(part0);
	}

	if (!mtd_is_partition(part0)) {
		printk(KERN_ERR DRV_NAME ": mtd0 is not a partition\n");
		put_mtd_device(part0);
		return -ENODEV;
	}

	mp = (struct mtd_part_compat *)part0;
	parent_mtd = mp->master;

	if (!parent_mtd || !parent_mtd->name) {
		printk(KERN_ERR DRV_NAME ": master pointer looked invalid\n");
		put_mtd_device(part0);
		parent_mtd = NULL;
		return -EINVAL;
	}

	printk(KERN_INFO DRV_NAME ": found master '%s' size 0x%llx\n",
	       parent_mtd->name, (unsigned long long)parent_mtd->size);

	put_mtd_device(part0);

	for (i = 0; i < NUM_PARTS; i++) {
		if (part_offsets[i] + part_sizes[i] > parent_mtd->size) {
			printk(KERN_WARNING DRV_NAME
			       ": skipping %s (out of range)\n",
			       part_names[i]);
			continue;
		}

		name_copy = kstrdup(part_names[i], GFP_KERNEL);
		if (!name_copy) {
			ret = -ENOMEM;
			goto err_cleanup;
		}

		ret = mtd_add_partition(parent_mtd, name_copy,
					(long long)part_offsets[i],
					(long long)part_sizes[i]);
		if (ret) {
			printk(KERN_ERR DRV_NAME
			       ": mtd_add_partition(%s) failed: %d\n",
			       name_copy, ret);
			kfree(name_copy);
			goto err_cleanup;
		}

		registered_names[registered_count++] = name_copy;
	}

	printk(KERN_INFO DRV_NAME ": registered %d partitions\n",
	       registered_count);
	return 0;

err_cleanup:
	remove_our_partitions(parent_mtd);
	parent_mtd = NULL;
	return ret;
}

static void __exit nand_partitions_exit(void)
{
	if (parent_mtd) {
		remove_our_partitions(parent_mtd);
		parent_mtd = NULL;
	}
	printk(KERN_INFO DRV_NAME ": unloaded\n");
}

module_init(nand_partitions_init);
module_exit(nand_partitions_exit);

MODULE_DESCRIPTION("Register missing MTD partitions on Meraki MR33 NAND");
MODULE_LICENSE("GPL");
