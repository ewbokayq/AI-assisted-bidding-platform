<template>
  <FileSelectionPanel
    :uploading="wb.uploading"
    @upload="wb.uploadBatch"
    :tender-files="wb.tenderFiles"
    :bid-files="wb.bidFiles"
    :selected-tender-file-ids="wb.selectedTenderFileIds"
    :selected-bid-file-ids="wb.selectedBidFileIds"
    :format-size="wb.formatSize"
    :parse-status-type="wb.parseStatusType"
    :parse-status-text="wb.parseStatusText"
    @update:selected-tender-file-ids="wb.onTenderSelectionChange"
    @update:selected-bid-file-ids="wb.onBidSelectionChange"
  />
</template>

<script setup>
import { inject } from 'vue'

import FileSelectionPanel from './FileSelectionPanel.vue'

const wb = inject('wb')
</script>
