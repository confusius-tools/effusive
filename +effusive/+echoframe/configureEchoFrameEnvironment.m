function configureEchoFrameEnvironment()
% Set the EchoFrame environment variables that effusive relies on.
%
% EchoFrame reads these when `echoframe_mex` initializes, and they persist for
% the MATLAB process. Effusive owns the engine it runs in, so nothing needs to
% be restored afterwards.
%
% - `EF_STORAGE_SLOT_RINGS_{BF,PDI,TIMETAG}` are set to `1`. Each stream writes
%   asynchronously from a ring of slots so that the next ensemble cannot
%   overwrite a buffer the disk is still reading. EchoFrame leaves the BF ring
%   off by default to save memory (one beamformed frame per slot), and a BF
%   buffer overwritten in flight is stored corrupted without any error. The
%   per-stream variables are set because they override
%   `EF_STORAGE_SLOT_RINGS`.
% - `EF_PIN_RF` is set to `1`. It page-locks each RF buffer on first use, which
%   shortens the host-to-GPU transfer. That is only safe when the caller keeps
%   its RF buffers for the whole session, and VSX does so with
%   `Resource.RcvBuffer`. Launching effusive with `EF_PIN_RF=0` turns it off.
%
% See `core/storage/README.md` in EchoFrame for what each variable does.

    slotRings = {'EF_STORAGE_SLOT_RINGS_BF', ...
                 'EF_STORAGE_SLOT_RINGS_PDI', ...
                 'EF_STORAGE_SLOT_RINGS_TIMETAG'};
    for iRing = 1:numel(slotRings)
        setenv(slotRings{iRing}, '1');
    end
    % An EF_PIN_RF already set in the environment wins, to test without pinning.
    if isempty(getenv('EF_PIN_RF'))
        setenv('EF_PIN_RF', '1');
    end
end
