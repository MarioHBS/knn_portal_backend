"""Implementação dos endpoints para o perfil de funcionário (employee)."""

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status

from src.auth import JWTPayload, validate_employee_role
from src.db import firestore_client, postgres_client, with_circuit_breaker
from src.models import (
    EmployeePartnerFavorite,
    FavoriteRequest,
    FavoriteResponse,
    FavoritesResponse,
    PartnerDetail,
    PartnerDetailResponse,
    PartnerListResponse,
    PartnerModel,
    ValidationCodeCreationRequest,
)
from src.models.benefit import BenefitListResponse
from src.models.employee import EmployeeFirestoreDTO, EmployeeModel
from src.utils import logger
from src.utils.benefits_reader import EMPLOYEE_AUDIENCES, read_benefits
from src.utils.partners_service import PartnersService
from src.utils.validation_codes import issue_validation_code
from src.utils.validation_history import list_used_codes

# Criar router
router = APIRouter(tags=["employee"])

# Dependência para validação de funcionário
employee_dependency = Depends(validate_employee_role)


@router.get("/me", response_model=EmployeeModel)
async def get_employee_profile(
    current_user: JWTPayload = employee_dependency,
) -> EmployeeModel:
    """
    Retorna os dados do próprio funcionário a partir da coleção 'employees'.

    O funcionário só acessa o documento identificado por current_user.entity_id,
    restrito ao tenant do token.
    """
    employee_id = current_user.entity_id
    if not employee_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": {
                    "code": "MISSING_ENTITY_ID",
                    "msg": "O token não contém o entity_id do funcionário",
                }
            },
        )

    try:
        employee_doc = await firestore_client.get_document(
            "employees", employee_id, tenant_id=current_user.tenant
        )
        if not employee_doc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={
                    "error": {"code": "NOT_FOUND", "msg": "Funcionário não encontrado"}
                },
            )

        return EmployeeFirestoreDTO(**employee_doc).to_model(emp_id=employee_id)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Erro ao obter perfil do funcionário {employee_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "error": {
                    "code": "SERVER_ERROR",
                    "msg": "Erro ao obter perfil do funcionário",
                }
            },
        ) from e


@router.get("/partners", response_model=PartnerListResponse)
async def list_partners(
    cat: str | None = Query(None, description="Filtro por categoria"),
    ord: str | None = Query("name", description="Ordenação (name, category)"),
    limit: int = Query(20, ge=1, le=100, description="Limite de resultados"),
    offset: int = Query(0, ge=0, description="Offset para paginação"),
    current_user: JWTPayload = employee_dependency,
) -> PartnerListResponse:
    """
    Lista parceiros disponíveis para funcionários com filtros e paginação.

    Endpoint específico para funcionários com as seguintes características:
    - Utiliza circuit breaker para alta disponibilidade
    - Ordenação habilitada por padrão
    - Acesso apenas a parceiros ativos
    """
    try:
        partners, _total = await PartnersService.list_partners_common(
            current_user=current_user,
            cat=cat,
            ord=ord,
            limit=limit,
            offset=offset,
            use_circuit_breaker=True,  # Habilitado para funcionários
            enable_ordering=True,  # Habilitado para funcionários
        )
        return PartnerListResponse(data=partners)

    except Exception as e:
        logger.error(
            f"Erro ao listar parceiros para funcionário {current_user.sub}: {e}"
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "error": {"code": "INTERNAL_ERROR", "msg": "Erro interno do servidor"}
            },
        ) from e


@router.get("/benefits", response_model=BenefitListResponse)
async def list_benefits(
    cat: str | None = Query(None, description="Filtro por categoria do benefício"),
    limit: int = Query(50, ge=1, le=200, description="Número máximo de benefícios"),
    offset: int = Query(0, ge=0, description="Offset para paginação"),
    current_user: JWTPayload = employee_dependency,
):
    """
    Lista benefícios disponíveis para funcionários no tenant atual.

    Mesmas regras de `/student/benefits`, com público "employee" ou "all".
    """
    try:
        paginated = await read_benefits(
            firestore_client,
            tenant_id=current_user.tenant,
            accepted_audiences=EMPLOYEE_AUDIENCES,
            cat=cat,
            limit=limit,
            offset=offset,
            log_prefix="employee/benefits",
        )
        return BenefitListResponse(msg="ok", data=paginated)

    except Exception as e:
        logger.error(
            f"Erro ao listar benefícios para funcionários: {str(e)}", exc_info=True
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "error": {
                    "code": "SERVER_ERROR",
                    "msg": "Erro ao listar benefícios disponíveis",
                }
            },
        ) from e


def _employee_entity_id(current_user: JWTPayload) -> str:
    """Chave dos dados do funcionário: o entity_id do token (nunca o UID do Firebase)."""
    if not current_user.entity_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": {
                    "code": "MISSING_ENTITY_ID",
                    "msg": "O token não contém o entity_id do funcionário",
                }
            },
        )
    return current_user.entity_id


async def _count_employee_favorites(tenant_id: str, employee_id: str) -> int:
    """Conta os favoritos do funcionário (um documento por favorito em employees_fav)."""
    favorites = await firestore_client.query_documents(
        "employees_fav",
        tenant_id=tenant_id,
        filters=[("employee_id", "==", employee_id)],
        limit=500,
    )
    return len(favorites)


@router.get("/me/fav", response_model=FavoritesResponse)
async def get_employee_favorites(
    current_user: JWTPayload = employee_dependency,
):
    """
    Retorna a lista de parceiros favoritos do funcionário.

    Coleção utilizada: employees_fav (um documento por favorito).
    """
    employee_id = _employee_entity_id(current_user)
    try:
        favorites = await firestore_client.query_documents(
            "employees_fav",
            tenant_id=current_user.tenant,
            filters=[("employee_id", "==", employee_id)],
            limit=100,
        )

        favorite_partners: list[PartnerModel] = []
        for favorite in favorites:
            partner_id = favorite.get("partner_id")
            if not partner_id:
                continue
            partner = await firestore_client.get_document(
                "partners", partner_id, tenant_id=current_user.tenant
            )
            if not partner or not partner.get("active", False):
                continue
            try:
                favorite_partners.append(PartnerModel(**partner))
            except Exception as e:
                # Parceiro com dado inválido não derruba a lista inteira.
                logger.error(
                    f"Favorito {partner_id} ignorado: dados inválidos ({type(e).__name__})"
                )

        return {"data": favorite_partners, "msg": "ok"}

    except Exception as e:
        logger.error(f"Erro ao obter favoritos do funcionário: {str(e)}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "error": {
                    "code": "SERVER_ERROR",
                    "msg": "Erro ao obter favoritos do funcionário",
                }
            },
        ) from e


@router.post("/me/fav", response_model=FavoriteResponse)
async def add_employee_favorite(
    request: FavoriteRequest, current_user: JWTPayload = employee_dependency
):
    """
    Adiciona um parceiro à lista de favoritos do funcionário.

    Estrutura: um documento por favorito na coleção employees_fav.
    """
    employee_id = _employee_entity_id(current_user)
    partner_id_value = request.partner_id
    try:
        partner = await firestore_client.get_document(
            "partners", partner_id_value, tenant_id=current_user.tenant
        )
        if not partner or not partner.get("active", False):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={
                    "error": {"code": "NOT_FOUND", "msg": "Parceiro não encontrado"}
                },
            )

        favorite_doc_id = f"{employee_id}_{partner_id_value}"
        existing = await firestore_client.get_document(
            "employees_fav", favorite_doc_id, tenant_id=current_user.tenant
        )
        if existing:
            return FavoriteResponse(
                success=True,
                message="Parceiro já está nos favoritos",
                favorites_count=await _count_employee_favorites(
                    current_user.tenant, employee_id
                ),
            )

        favorite_data = EmployeePartnerFavorite(
            employee_id=employee_id, partner_id=partner_id_value
        ).model_dump(mode="json")
        favorite_data["tenant_id"] = current_user.tenant
        await firestore_client.create_document(
            "employees_fav", favorite_doc_id, favorite_data
        )

        return FavoriteResponse(
            success=True,
            message="Parceiro adicionado aos favoritos com sucesso",
            favorites_count=await _count_employee_favorites(
                current_user.tenant, employee_id
            ),
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Erro ao adicionar favorito do funcionário: {str(e)}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "error": {
                    "code": "SERVER_ERROR",
                    "msg": "Erro ao adicionar favorito",
                }
            },
        ) from e


@router.post("/validation-codes", status_code=status.HTTP_201_CREATED)
async def create_validation_code(
    request: ValidationCodeCreationRequest,
    current_user: JWTPayload = Depends(validate_employee_role),
):
    """
    Gera um código de validação de 6 dígitos (10 minutos) para um parceiro.
    """
    if not current_user.entity_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": {
                    "code": "MISSING_ENTITY_ID",
                    "msg": "O token não contém o entity_id do funcionário",
                }
            },
        )
    try:
        return await issue_validation_code(
            tenant_id=current_user.tenant,
            partner_id=request.partner_id,
            employee_id=current_user.entity_id,
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(
            f"Erro ao criar código de validação para o parceiro {request.partner_id}: {str(e)}",
            exc_info=True,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "error": {
                    "code": "VALIDATION_CODE_CREATION_FAILED",
                    "msg": "Não foi possível gerar o código de validação.",
                }
            },
        ) from e


@router.delete("/me/fav/{partner_id}", response_model=FavoriteResponse)
async def remove_employee_favorite(
    partner_id: str = Path(..., description="ID do parceiro"),
    current_user: JWTPayload = employee_dependency,
):
    """
    Remove um parceiro da lista de favoritos do funcionário.
    """
    employee_id = _employee_entity_id(current_user)
    try:
        favorite_doc_id = f"{employee_id}_{partner_id}"
        existing = await firestore_client.get_document(
            "employees_fav", favorite_doc_id, tenant_id=current_user.tenant
        )
        if not existing:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={
                    "error": {"code": "NOT_FOUND", "msg": "Favorito não encontrado"}
                },
            )

        await firestore_client.delete_document("employees_fav", favorite_doc_id)

        return FavoriteResponse(
            success=True,
            message="Parceiro removido dos favoritos com sucesso",
            favorites_count=await _count_employee_favorites(
                current_user.tenant, employee_id
            ),
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Erro ao remover favorito do funcionário: {str(e)}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "error": {"code": "SERVER_ERROR", "msg": "Erro ao remover favorito"}
            },
        ) from e


@router.get("/me/history")
async def get_employee_validation_history(
    current_user: JWTPayload = employee_dependency,
):
    """
    Retorna o histórico de códigos de validação usados pelo funcionário.
    """
    employee_id = _employee_entity_id(current_user)
    try:
        return await list_used_codes(
            tenant_id=current_user.tenant,
            owner_field="employee_id",
            owner_id=employee_id,
        )

    except Exception as e:
        logger.error(f"Erro ao buscar histórico do funcionário: {str(e)}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "error": {
                    "code": "SERVER_ERROR",
                    "msg": "Erro ao buscar histórico",
                }
            },
        ) from e


@router.get("/partners/{id}", response_model=PartnerDetailResponse)
async def get_partner_details(
    id: str = Path(..., description="ID do parceiro"),
    current_user: JWTPayload = employee_dependency,
):
    """
    Retorna detalhes de um parceiro específico com suas promoções ativas para funcionários.
    """
    try:
        now = datetime.now()

        # Buscar parceiro
        async def get_firestore_partner():
            return await firestore_client.get_document(
                "partners", id, tenant_id=current_user.tenant
            )

        async def get_postgres_partner():
            return await postgres_client.get_document(
                "partners", id, tenant_id=current_user.tenant
            )

        partner_result = await with_circuit_breaker(
            get_firestore_partner, get_postgres_partner
        )
        partner = partner_result.get("data")

        if not partner or not partner.get("active"):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={
                    "error": {
                        "code": "PARTNER_NOT_FOUND",
                        "msg": "Parceiro não encontrado ou inativo",
                    }
                },
            )

        # Buscar promoções ativas do parceiro para funcionários
        async def get_firestore_promotions():
            return await firestore_client.query_documents(
                "promotions",
                filters=[
                    ("partner_id", "==", id),
                    ("active", "==", True),
                    ("valid_from", "<=", now),
                    ("valid_to", ">=", now),
                    ("audience", "array_contains_any", ["employee"]),
                ],
            )

        async def get_postgres_promotions():
            return await postgres_client.query_documents(
                "promotions",
                filters=[
                    ("partner_id", "==", id),
                    ("active", "==", True),
                    ("valid_from", "<=", now),
                    ("valid_to", ">=", now),
                ],
            )

        promotions_result = await with_circuit_breaker(
            get_firestore_promotions, get_postgres_promotions
        )

        # Construir resposta
        partner_detail = PartnerDetail(
            **partner, promotions=promotions_result.get("items", [])
        )

        return {"data": partner_detail, "msg": "ok"}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Erro ao obter detalhes do parceiro {id}: {str(e)}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "error": {
                    "code": "SERVER_ERROR",
                    "msg": "Erro ao obter detalhes do parceiro",
                }
            },
        ) from e
