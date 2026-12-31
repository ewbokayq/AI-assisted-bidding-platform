import logging
from importlib.util import find_spec
from tempfile import NamedTemporaryFile

from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.ai_score_result import AIScoreResult
from app.models.evidence_candidate import EvidenceCandidate
from app.models.score_item import ScoreItem
from app.services.llm_client import llm_client
from app.services.vector_store_service import vector_store_service


logger = logging.getLogger(__name__)


class PreflightError(ValueError):
    """A launch blocked by an environment check can be rechecked from the UI."""


class EvaluationPreflightService:
    def _environment_checks(self, model_id: str | None) -> list[dict]:
        return [self._check_intranet_llm(model_id), self._check_embedding(), self._check_chroma_writable()]

    def validate_for_start(self, model_id: str) -> None:
        # The transaction already checked file ownership, existence and type.
        # No model inference, history or demo-statistics queries on the submission path.
        failed = [check["message"] for check in self._environment_checks(model_id) if not check["passed"]]
        if failed:
            raise PreflightError("；".join(failed))

    def run_preflight(
        self,
        db: Session,
        project_id: int,
        tender_file_ids: list[int],
        bid_file_ids: list[int],
        llm_model_id: str | None = None,
    ) -> dict:
        checks: list[dict] = []

        if not tender_file_ids:
            checks.append(self._check(False, "tender_files", "请至少选择1个招标文件"))
        else:
            checks.append(self._check(True, "tender_files", f"已选择 {len(tender_file_ids)} 个招标文件"))

        if not bid_file_ids:
            checks.append(self._check(False, "bid_files", "请至少选择1个投标文件"))
        else:
            checks.append(self._check(True, "bid_files", f"已选择 {len(bid_file_ids)} 个投标文件"))

        if tender_file_ids and bid_file_ids:
            checks.extend(self._check_selected_files(db, project_id, tender_file_ids, bid_file_ids))

        checks.extend(self._environment_checks(llm_model_id))

        stats = self._collect_demo_stats(db, project_id, tender_file_ids, bid_file_ids)
        ready = all(item["passed"] for item in checks)
        failed_messages = [item["message"] for item in checks if not item["passed"]]

        return {
            "ready": ready,
            "checks": checks,
            "stats": stats,
            "message": failed_messages[0] if failed_messages else "前置校验通过，可以开始一键AI评标",
        }

    def _check(self, passed: bool, key: str, message: str) -> dict:
        return {"key": key, "passed": passed, "message": message}

    def _check_selected_files(
        self,
        db: Session,
        project_id: int,
        tender_file_ids: list[int],
        bid_file_ids: list[int],
    ) -> list[dict]:
        from app.services.evaluation_workflow_service import evaluation_workflow_service

        results: list[dict] = []
        try:
            evaluation_workflow_service.validate_workflow_files(
                db,
                project_id,
                tender_file_ids,
                bid_file_ids,
            )
            results.append(
                self._check(True, "files_exist", "所选招标文件与投标文件均存在且可访问")
            )
            results.append(self._check(True, "file_types", "文件类型校验通过（招标/投标）"))
            results.append(self._check(True, "files_uploaded", "所选文件均已上传成功"))
        except ValueError as exc:
            message = str(exc)
            if "删除" in message or "不存在" in message:
                results.append(self._check(False, "files_exist", message))
            elif "招标" in message or "投标" in message:
                results.append(self._check(False, "file_types", message))
            else:
                results.append(self._check(False, "files_exist", message))
        return results

    def _check_intranet_llm(self, model_id: str | None = None) -> dict:
        try:
            llm_client._validate_config(model_id)
            return self._check(
                True,
                "intranet_llm",
                f"内网大模型配置正常（{llm_client.get_display_name(model_id)}）",
            )
        except ValueError as exc:
            return self._check(False, "intranet_llm", str(exc))

    def _check_embedding(self) -> dict:
        model_source = settings.embedding_model_source
        if not (model_source or "").strip():
            return self._check(False, "embedding_model", "Embedding 模型名称或路径未配置")
        provider = settings.EMBEDDING_PROVIDER.strip().lower()
        if provider not in {"local", "remote", "company_api"}:
            return self._check(False, "embedding_model", "Embedding 服务类型不正确")
        # The API process must not load a local model runtime on every cold start.
        # Inference (with the actual import for local models) runs in the indexing worker.
        dependency = {"local": "sentence_transformers", "remote": "requests"}.get(provider)
        if dependency and find_spec(dependency) is None:
            return self._check(False, "embedding_model", f"Embedding 依赖未安装，请安装 {dependency}")
        if provider != "local" and not settings.EMBEDDING_API_URL.strip():
            return self._check(False, "embedding_model", "未配置 Embedding 接口地址")
        if provider == "company_api":
            if not settings.EMBEDDING_API_KEY.strip():
                return self._check(False, "embedding_model", "未配置 Embedding 接口密钥")
            if settings.EMBEDDING_RESPONSE_FORMAT != "openai_data_indexed":
                return self._check(False, "embedding_model", "Embedding 响应格式尚未验证，请联系管理员")
        return self._check(
            True,
            "embedding_model",
            f"Embedding 环境正常（模型 {model_source}，首次索引时将自动加载）",
        )

    def _check_chroma_writable(self) -> dict:
        try:
            persist_dir = vector_store_service.persist_dir
            persist_dir.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(dir=persist_dir, prefix=".preflight-") as probe:
                probe.write(b"ok")
            return self._check(True, "vector_store", "向量库目录可写")
        except Exception as exc:
            return self._check(False, "vector_store", f"向量库目录不可写：{type(exc).__name__}")

    def _collect_demo_stats(
        self,
        db: Session,
        project_id: int,
        tender_file_ids: list[int],
        bid_file_ids: list[int],
    ) -> dict:
        # 彻底禁止“历史累计污染”：演示数据状态只统计当前文件组合的 selection_hash。
        # 当前组合无法计算 selection_hash（未选满或缺参）时，统一显示 0。
        if not (tender_file_ids and bid_file_ids):
            return {
                "tender_file_count": len(tender_file_ids),
                "bid_file_count": len(bid_file_ids),
                "score_item_count": 0,
                "evidence_count": 0,
                "ai_score_count": 0,
            }

        from app.services.evaluation_workflow_service import evaluation_workflow_service

        selection_hash = evaluation_workflow_service.compute_selection_hash(
            project_id,
            tender_file_ids,
            bid_file_ids,
        )

        score_item_count = (
            db.query(ScoreItem)
            .filter(
                ScoreItem.project_id == project_id,
                ScoreItem.selection_hash == selection_hash,
                ScoreItem.live_clause(),
            )
            .count()
        )

        evidence_count = (
            db.query(EvidenceCandidate)
            .filter(
                EvidenceCandidate.project_id == project_id,
                EvidenceCandidate.selection_hash == selection_hash,
            )
            .count()
        )

        ai_score_count = (
            db.query(AIScoreResult)
            .filter(
                AIScoreResult.project_id == project_id,
                AIScoreResult.selection_hash == selection_hash,
            )
            .count()
        )

        return {
            "tender_file_count": len(tender_file_ids),
            "bid_file_count": len(bid_file_ids),
            "score_item_count": score_item_count,
            "evidence_count": evidence_count,
            "ai_score_count": ai_score_count,
        }


evaluation_preflight_service = EvaluationPreflightService()
