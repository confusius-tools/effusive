function setup()
% Initialize Effusive for napari-driven acquisition.
%
% Called synchronously from the Python `matlab_worker.py` subprocess
% after shared memory segments have been created by the napari viewer.
% Returns after all setup is complete.  The worker then calls `VSX()`,
% which blocks for the duration of the acquisition session.
%
% Notes
% -----
% Base workspace variables (set by `matlab_worker.py` before this
% function is called):
%
% - `EFFUSIVE_PATH` (char): Path to the Effusive repo root.
% - `probeName` (char): Probe identifier. One of `'L22-14v'`,
%   `'L35-16vX'`, or `'MiniProbe'`.
% - `probeHasIdChip` (logical): `false` when the connected probe of this model
%   reports no ID, such as a modified L22-14v.
% - `transmitFrequency` (double): Transmit frequency [MHz].
% - `dmaCheck` (logical): Run the sequence only to time the DMA link: every
%   element's transmit apodization is zero, EchoFrame is not started, nothing is
%   saved, and the runtime callback honours only a stop.
% - `storagePath` (char): Root directory for saved session folders.
% - `sessionId` (char): Session identifier shared with the viewer log.
% - `voltage` (double): Initial transmit voltage [V].
% - `transmitAperturePercentage` (double): Initial TX aperture [%].
% - `receiveAperturePercentage` (double): Initial RX aperture [%].
% - `txrxPeriodUs` (double): Integer time between TX/RX events [us].
% - `transmitPulseLength` (double): Pulse length [half cycles].
% - `nTransmissions` (double): Number of compounded angles.
% - `nRepeats` (double): Ensemble size.
% - `planewaveOpeningAngle` (double): Total steering angle range [deg].
% - `desiredEndDepthMm` (double): Imaging depth [mm].
% - `soundSpeed` (double): Speed of sound of the sequence [m/s].
% - `tgcGain` (double): Initial TGC gain.
% - `tgcControlPoints` (double): Initial Verasonics TGC control points.
% - `simulateMode` (double): `0` for real hardware, `1` for Media
%   simulation, `2` for `RcvData` playback simulation.
% - `rcvDataMatFile` (char, optional): MAT file containing `RcvData`
%   used when `simulateMode = 2`.
% - `sharedMemoryNameMeta` (char): Shared memory name for the cf_meta
%   segment.
% - `sharedMemoryNameBmode` (char): Shared memory name for the cf_bmode
%   segment.
% - `sharedMemoryNamePdi` (char): Shared memory name for the cf_pdi
%   segment.
% - `sharedMemoryNameCmd` (char): Shared memory name for the cf_cmd
%   segment.
% - `sharedMemoryNameStack` (char): Shared memory name for the cf_stack
%   segment.
% - `sharedMemoryNameRf` (char): Shared memory name for the cf_rf
%   segment.
% - `sharedMemoryNameAck` (char): Shared memory name for the cf_ack
%   segment.
%
% After `effusive.napari.setup` returns, the cf_meta segment
% contains:
%
% - `frame_counter` (uint64): `0` -- incremented by
%   `publishProcessedFrame` during acquisition.
% - `nz` (int32): Image height in pixels.
% - `nx` (int32): Image width in pixels.
% - `z_start_mm` (float32): Depth-axis start [mm].
% - `z_end_mm` (float32): Depth-axis end [mm].
% - `x_start_mm` (float32): Lateral-axis start [mm].
% - `x_end_mm` (float32): Lateral-axis end [mm].
% - `runtime_flags` (uint32): Runtime bitmask where bit 0 indicates save
%   active and bit 1 indicates freeze active.
% - `ensemble_time_s` (float64): Hardware time tag of the current ensemble
%   in seconds since counter reset; `0` in simulate mode.
%
% After `effusive.napari.setup` returns, the base workspace also
% contains `FrameRuntimeState` (struct), the inter-callback data bus used
% by `processRFEnsembleBlock`, `processRuntimeControl`, and
% `publishProcessedFrame`. All fields are empty/false at startup and
% populated on the first processed frame.

    %% Read Python-provided parameters from base workspace.
    EFFUSIVE_PATH            = evalin('base', 'EFFUSIVE_PATH');
    probeName                   = evalin('base', 'probeName');
    probeHasIdChip              = evalin('base', 'probeHasIdChip');
    transmitFrequency           = evalin('base', 'transmitFrequency');
    dmaCheck                    = evalin('base', 'dmaCheck');
    storagePath                 = evalin('base', 'storagePath');
    sessionId                   = evalin('base', 'sessionId');
    bidsSubject                 = evalin('base', 'bidsSubject');
    bidsSession                 = evalin('base', 'bidsSession');
    bidsTask                    = evalin('base', 'bidsTask');
    bidsAcq                     = evalin('base', 'bidsAcq');
    bidsProc                    = evalin('base', 'bidsProc');
    bidsRun                     = evalin('base', 'bidsRun');
    voltage                     = evalin('base', 'voltage');
    transmitAperturePercentage  = evalin('base', 'transmitAperturePercentage');
    receiveAperturePercentage   = evalin('base', 'receiveAperturePercentage');
    txrxPeriodUs                = evalin('base', 'txrxPeriodUs');
    transmitPulseLength         = evalin('base', 'transmitPulseLength');
    nTransmissions              = evalin('base', 'nTransmissions');
    nRepeats                    = evalin('base', 'nRepeats');
    opening_angle               = evalin('base', 'planewaveOpeningAngle');
    desiredEndDepthMm           = evalin('base', 'desiredEndDepthMm');
    soundSpeed                  = evalin('base', 'soundSpeed');
    tgcGain                     = evalin('base', 'tgcGain');
    tgcControlPoints            = evalin('base', 'tgcControlPoints');
    simulateMode                = evalin('base', 'simulateMode');
    if evalin('base', 'exist(''rcvDataMatFile'', ''var'') == 1')
        rcvDataMatFile = evalin('base', 'rcvDataMatFile');
    else
        rcvDataMatFile = '';
    end

    %% Add Effusive path.
    addpath(genpath(EFFUSIVE_PATH));

    %% Storage spec.
    initialStorageConfig = cfReadInitialStorageConfig(evalin('base', 'sharedMemoryNameCmd'));
    if dmaCheck
        % Saving needs EchoFrame, which the DMA check does not start.
        initialStorageConfig = effusive.control.requestedStorageConfig(false, false, false, false, false);
    end
    if isempty(sessionId)
        sessionId = char(datetime('now', 'Format', 'yyyy-MM-dd_HHmmss'));
    end
    sessionPath = fullfile( ...
        storagePath, 'effusive_runtime', sessionId ...
    );
    fileStem = '';
    try
        sessionLabel = char(string(bidsSession));
        if isempty(strtrim(sessionLabel))
            sessionLabel = char(datetime('today', 'Format', 'yyyyMMdd'));
        end
        effusive.bids.buildDataDirectory( ...
            storagePath, bidsSubject, sessionLabel, 'fusi' ...
        );
        resolvedRun = double(bidsRun);
        fileStem = effusive.bids.buildStem( ...
            bidsSubject, sessionLabel, resolvedRun, bidsTask, bidsAcq, bidsProc, true ...
        );
        bidsSession = sessionLabel;
    catch ME
        effusive.util.logMessage( ...
            'BIDS manual storage preview unavailable during setup: %s', ...
            ME.message ...
        );
    end
    if ~isfolder(sessionPath)
        mkdir(sessionPath);
    end
    StorageSpec.storageRootPath      = storagePath;
    StorageSpec.folderStoragePath     = sessionPath;
    StorageSpec.filePath              = sessionPath;
    StorageSpec.fileStem              = fileStem;
    StorageSpec.bfFilename            = '';
    StorageSpec.pdiFilename           = '';
    StorageSpec.rfFilename            = '';
    StorageSpec.rfTimeTagFilename     = '';
    StorageSpec.parameterFilename     = '';
    if ~isempty(fileStem)
        StorageSpec.bfFilename = sprintf('%s_iq', fileStem);
        StorageSpec.pdiFilename = sprintf('%s_pwd', fileStem);
        StorageSpec.rfFilename = sprintf('%s_rf', fileStem);
        StorageSpec.rfTimeTagFilename = sprintf('%s_rftimestamps', fileStem);
        StorageSpec.parameterFilename = sprintf('%s_seq.mat', fileStem);
    end
    StorageSpec.experimentStoragePath = '';

    BidsSpec = struct( ...
        'subject', char(string(bidsSubject)), ...
        'session', char(string(bidsSession)), ...
        'task', char(string(bidsTask)), ...
        'acq', char(string(bidsAcq)), ...
        'proc', char(string(bidsProc)), ...
        'run', double(bidsRun) ...
    );
    StorageSpec.saveRF                = initialStorageConfig.saveRF;
    StorageSpec.saveBF                = initialStorageConfig.saveBF;
    StorageSpec.savePDI               = initialStorageConfig.savePDI;
    StorageSpec.saveRFTimeTag         = initialStorageConfig.saveRFTimeTag;
    StorageSpec.preallocateFullFile   = false;

    %% Info struct.
    Info.motorHandle            = [];
    Info.verasonics_file_name   = fullfile( ...
        sessionPath, sprintf('vsx_effusive_%s', sessionId) ...
    );

    % The experiment length is filled in when a recording starts.
    ExperimentSpec = struct();

    %% Configure probe sequence.
    effusive.util.logMessage('Configuring probe: %s', probeName);
    samplingMode = cfDefaultSamplingMode(probeName);
    playbackSize = [];
    playbackSamples = NaN;
    if simulateMode == 2
        % Replay records as many samples per event as the RF it replays.
        playbackSize = cfLoadRcvData(rcvDataMatFile);
        playbackSamples = cfPlaybackSamples(playbackSize, nTransmissions * nRepeats);
    end
    % Only real hardware tags its RF. Simulation and RcvData playback carry
    % none, and checking them would report corruption that is not there.
    % TODO: skip the check when hardware accumulation is on, once it is
    % supported, until the effect of accumulation on the tags is known.
    sequence = effusive.sequences.configurePowerDopplerSequence( ...
        probeName, ...
        txrxPeriodUs=txrxPeriodUs, ...
        transmitPulseLength=transmitPulseLength, ...
        transmitFrequency=transmitFrequency, ...
        transmitAperturePercentage=transmitAperturePercentage, ...
        receiveAperturePercentage=receiveAperturePercentage, ...
        desiredEndDepthMm=desiredEndDepthMm, ...
        c0=soundSpeed, ...
        nTransmissions=nTransmissions, ...
        nRepeats=nRepeats, ...
        planewaveOpeningAngle=opening_angle, ...
        samplingMode=samplingMode, ...
        tgcGain=tgcGain, ...
        tgcControlPoints=tgcControlPoints, ...
        initialTransmitVoltage=voltage, ...
        nSamples=playbackSamples, ...
        hasTimeTags=(simulateMode == 0));

    % Verasonics sequence structs.
    Trans = sequence.Trans;
    Resource = sequence.Resource;
    Resource.Parameters.simulateMode = double(simulateMode);
    if Resource.Parameters.simulateMode == 0
        expectedId = Trans.id;
        if ~probeHasIdChip && expectedId ~= -1
            effusive.util.logMessage(['The %s is set to report no ID, so neither ' ...
                'VSX nor effusive can check that it is the connected probe.'], probeName);
            expectedId = -1;
        end
        effusive.vantage.checkConnectedProbe(probeName, expectedId, Resource);
    end
    if Resource.Parameters.simulateMode == 1
        if ~isfield(Resource, 'System') || isempty(Resource.System)
            Resource.System = struct();
        end
        % Keep simulation independent of hardware while preserving normal
        % transfer/update behavior used by waitForTransferComplete.
        Resource.System.Product = 'SoftwareOnly';
    end
    TX = sequence.TX;
    if dmaCheck
        for k = 1:numel(TX)
            TX(k).Apod(:) = 0;
        end
        effusive.util.logMessage(['DMA check: every element''s transmit apodization ' ...
            'is zero, so nothing is transmitted, and EchoFrame is not started.']);
    end
    TW = sequence.TW;
    Receive = sequence.Receive;
    TGC = sequence.TGC;
    SeqControl = sequence.SeqControl;
    Event = sequence.Event;
    Process = sequence.Process;
    RcvProfile = sequence.RcvProfile;
    TPC = sequence.TPC;

    % EchoFrame specs structs.
    ProbeSpec = sequence.ProbeSpec;
    TransmitSpec = sequence.TransmitSpec;
    ReceiveSpec = sequence.ReceiveSpec;
    ReconSpec = sequence.ReconSpec;
    PDISpec = sequence.PDISpec;

    if Resource.Parameters.simulateMode == 2
        [Resource, Receive] = cfConfigureRcvDataPlayback( ...
            Resource, ReceiveSpec, Receive, playbackSize ...
        );
    end

    triggerOutEventIndex = sequence.triggerOutEventIndex;

    %% Control variables (read by processRFEnsembleBlock and processRuntimeControl).
    storeEchoFrameOutput = initialStorageConfig.initialized;
    svdUpdateFlag = 0;
    % SVD noise (lower) threshold, a 0-1 fraction like svdThreshold. 0 rejects none.
    svdLowerThreshold = single(0);
    svdNoiseUpdateFlag = 0;
    % Fractional threshold (0-1), matches PDISpec.threshold.
    svdThreshold = single(0.40); 
    updateCropping = 0;
    freeze               = 0; % freeze flag for VSX acquisition control
    freezeResumedByNapari = 0; % resume ack flag emitted on first frame after unfreeze

    rfSamplesPerFrame = double(ReceiveSpec.nSamples) ...
        * double(ReceiveSpec.nTransmissions) ...
        * double(ReceiveSpec.nRepeats) ...
        * double(Resource.Parameters.numRcvChannels);
    effusive.util.logMessage( ...
        ['EchoFrame init: probe=%s fc=%.3f MHz nSamples=%d nTx=%d ' ...
         'nRepeats=%d channels=%d rowsPerFrame=%d recon=[%d x %d] ' ...
         'rfSamples/frame=%.3g'], ...
        probeName, ...
        double(Trans.frequency), ...
        int32(ReceiveSpec.nSamples), ...
        int32(ReceiveSpec.nTransmissions), ...
        int32(ReceiveSpec.nRepeats), ...
        int32(Resource.Parameters.numRcvChannels), ...
        int32(Resource.RcvBuffer(1).rowsPerFrame), ...
        int32(numel(ReconSpec.zAxis)), ...
        int32(numel(ReconSpec.xAxis)), ...
        rfSamplesPerFrame ...
    );

    %% Initialize EchoFrame MEX.
    % Before init, a MEX with the RF time-tag check answers "EchoFrame is not
    % initialized." and one without it "Unknown command.". Without the check,
    % the first ensemble would fail with that bare message.
    % EchoFrame takes its plane-wave delays from the transmitting elements, so it
    % cannot start with the zero apodization of the DMA check.
    if ~dmaCheck
        try
            echoframe_mex('time_tag_report');
        catch err
            if contains(err.message, 'Unknown command')
                error('effusive:echoframe:unsupportedMex', ['The EchoFrame MEX in %s ' ...
                    'has no RF time-tag check. Build it from the effusive-0.2.0 tag ' ...
                    'of the sdiebolt/EchoFrame fork.'], fileparts(which('echoframe_mex')));
            end
        end
        effusive.echoframe.configureEchoFrameEnvironment();
        if initialStorageConfig.initialized
            [BFStorageSpec, PDIStorageSpec, RFTimeTagStorageSpec, RFStorageSpec] = effusive.echoframe.configureEchoFrameStorageSpecs( ...
                StorageSpec, ...
                ReceiveSpec, ...
                ReconSpec, ...
                PDISpec, ...
                ExperimentSpec, ...
                TransmitSpec, ...
                ProbeSpec ...
            );
            % effusive.echoframe.configureEchoFrameStorageSpecs modifies StorageSpec internally and assigns it back to the base
            % workspace.
            StorageSpec = evalin('base', 'StorageSpec');
            effusive.util.logMessage( ...
                'Storage path: %s', StorageSpec.experimentStoragePath ...
            );
            echoframe_mex( ...
                'init', ...
                ReceiveSpec, ...
                ReconSpec, ...
                PDISpec, ...
                BFStorageSpec, ...
                PDIStorageSpec, ...
                RFTimeTagStorageSpec, ...
                RFStorageSpec ...
            );
        else
            effusive.util.logMessage('Storage disabled at startup.');
            echoframe_mex('init', ReceiveSpec, ReconSpec, PDISpec);
        end
    end

    %% Write image geometry to cf_meta shared memory segment.
    % Determine output image size from ReconSpec z/x axes.
    % After cropping ROI: rows = croppingROI(2)-croppingROI(1), cols = (4)-(3)
    % If not cropping, use full z/x axis lengths.
    nz_full = numel(ReconSpec.zAxis);
    nx_full = numel(ReconSpec.xAxis);
    nz_out  = int32(nz_full);
    nx_out  = int32(nx_full);

    % zAxis and xAxis units: assumed to be in mm already.
    z_start_mm = single(ReconSpec.zAxis(1));
    z_end_mm   = single(ReconSpec.zAxis(end));
    x_start_mm = single(ReconSpec.xAxis(1));
    x_end_mm   = single(ReconSpec.xAxis(end));

    cfMetaWrite( ...
        evalin('base', 'sharedMemoryNameMeta'), ...
        nz_out, ...
        nx_out, ...
        z_start_mm, ...
        z_end_mm, ...
        x_start_mm, ...
        x_end_mm, ...
        effusive.napari.metaRuntimeFlags(storeEchoFrameOutput, logical(false)) ...
    );
    effusive.util.logMessage('cf_meta written: nz=%d nx=%d z=[%.1f, %.1f] x=[%.1f, %.1f] mm', ...
        nz_out, nx_out, z_start_mm, z_end_mm, x_start_mm, x_end_mm);

    % The viewer sized the image segments from its own estimate of the grid: a
    % larger image would fail the first publish and end VSX.
    imageSegment = py.multiprocessing.shared_memory.SharedMemory( ...
        name=evalin('base', 'sharedMemoryNameBmode'), create=false);
    segmentBytes = double(imageSegment.size);
    imageSegment.close();
    imageBytes = 4 * double(nz_out) * double(nx_out);
    if imageBytes > segmentBytes
        error('effusive:napari:imageTooLarge', ...
            ['The %d x %d image needs %.2f MiB of shared memory, but the viewer ' ...
             'made room for %.2f MiB.'], ...
            nz_out, nx_out, imageBytes / 2^20, segmentBytes / 2^20);
    end

    %% Assign all base workspace variables required by VSX and callbacks.
    assignin('base', 'StorageSpec',              StorageSpec);
    assignin('base', 'BidsSpec',                 BidsSpec);
    assignin('base', 'Info',                     Info);
    assignin('base', 'ExperimentSpec',           ExperimentSpec);
    assignin('base', 'Resource',                 Resource);
    assignin('base', 'Trans',                    Trans);
    assignin('base', 'TX',                       TX);
    assignin('base', 'TW',                       TW);
    assignin('base', 'Receive',                  Receive);
    assignin('base', 'TGC',                      TGC);
    assignin('base', 'SeqControl',               SeqControl);
    assignin('base', 'Event',                    Event);
    assignin('base', 'Process',                  Process);
    assignin('base', 'RcvProfile',               RcvProfile);
    assignin('base', 'TPC',                      TPC);
    assignin('base', 'ProbeSpec',                ProbeSpec);
    assignin('base', 'TransmitSpec',             TransmitSpec);
    assignin('base', 'ReceiveSpec',              ReceiveSpec);
    assignin('base', 'ReconSpec',                ReconSpec);
    assignin('base', 'PDISpec',                  PDISpec);
    assignin('base', 'storageConfigApplied',     initialStorageConfig);
    assignin('base', 'storeEchoFrameOutput',     storeEchoFrameOutput);
    assignin('base', 'svdUpdateFlag',            svdUpdateFlag);
    assignin('base', 'svdLowerThreshold',        svdLowerThreshold);
    assignin('base', 'svdNoiseUpdateFlag',       svdNoiseUpdateFlag);
    assignin('base', 'svdThreshold',             svdThreshold);
    assignin('base', 'updateCropping',           updateCropping);
    assignin('base', 'freeze',                   freeze);
    assignin('base', 'freezeResumedByNapari',    freezeResumedByNapari);
    assignin('base', 'cfFreezeButtonHandle',     []);
    % Register freeze timer callback so VSX can check for unfreeze and stop
    % commands while acquisition is paused (uses "pull" technology vs VSX GUI's "push").
    assignin('base', 'Mcr_FreezeTimerFunction',  'effusive.napari.freezeCheck');
    assignin('base', 'triggerOutEventIndex',     triggerOutEventIndex);
    assignin('base', 'experimentControlOwner',   'manual');
    FrameRuntimeState = struct( ...
        'PDI',                    single([]), ...
        'Bmode',                  single([]), ...
        'RF',                     int16([]), ...
        'ensemble_time_s',        double(0), ...
        'publishRfSnapshot',      false, ...
        'rfSnapshotRequested',    false, ...
        'frameReady',             false, ...
        't_frame_start_tic',      uint64(0), ...
        't_last_publish_end_tic', uint64(0), ...
        't_vsx_wait_s',           double(0), ...
        't_echoframe_s',          double(0), ...
        't_time_tag_s',           double(0), ...
        't_process_s',            double(0), ...
        't_control_s',            double(0), ...
        't_control_start_s',      double(0) ...
    );
    BidsRuntimeState = struct( ...
        'saveActive', false, ...
        'acqTime', '', ...
        'summaryWritten', false ...
    );
    assignin('base', 'FrameRuntimeState',        FrameRuntimeState);
    assignin('base', 'BidsRuntimeState',         BidsRuntimeState);
    % RF time-tag integrity counts, shown in the viewer. Checked on hardware only.
    % The check runs on EchoFrame's GPU.
    assignin('base', 'timeTagCheckActive',       logical(ReceiveSpec.hasTimeTags) && ~dmaCheck);
    assignin('base', 'TimeTagIntegrity',         effusive.rf.newTimeTagIntegrity());

    %% Save base workspace MAT file required by VSX startup
    % setup is a function, so plain save() would only capture local
    % variables. evalin runs save() in the base workspace, which contains
    % all the variables written via assignin above.
    % filename must also be in the base workspace so VSX can read it on startup.
    filename = Info.verasonics_file_name;
    assignin('base', 'filename', filename);
    evalin('base', 'save(filename)');
    effusive.util.logMessage('Saved base workspace to %s.mat', filename);
    close all
    effusive.util.logMessage('Setup complete. VSX can now be started.');
end


function playbackSize = cfLoadRcvData(rcvDataMatFile)
% Load the `RcvData` to replay (`simulateMode = 2`) into the base workspace.
%
% Parameters
% ----------
% rcvDataMatFile : char
%     MAT file holding `RcvData`. Empty to use `RcvData` already in the base
%     workspace.
%
% Returns
% -------
% playbackSize : double (1, 3)
%     Rows, channels and frames of `RcvData{1}`.
    % Base workspace variables.
    hasRcvDataInBase = evalin('base', 'exist(''RcvData'', ''var'') == 1');

    rcvDataMatFile = char(string(rcvDataMatFile));
    rcvDataMatFile = strtrim(rcvDataMatFile);

    if ~isempty(rcvDataMatFile)
        if ~isfile(rcvDataMatFile)
            error('rcvDataMatFile not found: %s', rcvDataMatFile);
        end
        loadedData = load(rcvDataMatFile, 'RcvData');
        if ~isfield(loadedData, 'RcvData')
            error('MAT file %s does not contain RcvData.', rcvDataMatFile);
        end
        RcvData = loadedData.RcvData;
        assignin('base', 'RcvData', RcvData);
        effusive.util.logMessage('Loaded RcvData from %s.', rcvDataMatFile);
    elseif hasRcvDataInBase
        RcvData = evalin('base', 'RcvData');
        effusive.util.logMessage('Using preloaded RcvData from base workspace.');
    else
        error(['simulateMode=2 requires RcvData. Provide rcvDataMatFile ' ...
               'or preload RcvData in the base workspace.']);
    end

    if ~iscell(RcvData)
        RcvData = {RcvData};
        assignin('base', 'RcvData', RcvData);
    end

    if isempty(RcvData) || isempty(RcvData{1})
        error('RcvData must be a non-empty array or cell array.');
    end

    playbackData = RcvData{1};
    if ~isa(playbackData, 'int16')
        error('RcvData{1} must be int16 for Verasonics receive-buffer playback.');
    end
    if ndims(playbackData) > 3
        error('RcvData{1} must be 2-D or 3-D [rows, channels, frames].');
    end

    nRows = double(size(playbackData, 1));
    nChannels = double(size(playbackData, 2));
    nFrames = double(size(playbackData, 3));

    playbackSize = [nRows, nChannels, nFrames];
end


function nSamples = cfPlaybackSamples(playbackSize, eventsPerFrame)
% Return the samples per event of the RF to replay.
%
% Parameters
% ----------
% playbackSize : double (1, 3)
%     Rows, channels and frames of `RcvData{1}`.
% eventsPerFrame : double
%     TX/RX events per frame, `nTransmissions * nRepeats`.
%
% Returns
% -------
% nSamples : double
%     Samples per event.
    nRows = playbackSize(1);
    if mod(nRows, eventsPerFrame) ~= 0
        error(['RcvData rowsPerFrame (%d) is not divisible by nTransmissions*nRepeats ' ...
               '(%d). Check playback settings.'], ...
            int32(nRows), int32(eventsPerFrame));
    end
    nSamples = nRows / eventsPerFrame;
end


function [Resource, Receive] = cfConfigureRcvDataPlayback(Resource, ReceiveSpec, Receive, playbackSize)
% Point the receive buffer and `Receive` at the `RcvData` to replay.
%
% The sequence is built with the samples per event of the RF, so only the
% channels and frames are checked here.
%
% Parameters
% ----------
% Resource : struct
%     Verasonics resource structure.
% ReceiveSpec : struct
%     EchoFrame receive specification.
% Receive : struct
%     Verasonics receive structures.
% playbackSize : double (1, 3)
%     Rows, channels and frames of `RcvData{1}`.
%
% Returns
% -------
% Resource : struct
%     Resource with the receive buffer sized to `RcvData`.
% Receive : struct
%     Receive structures that read `RcvData` instead of simulating.
    nRows = playbackSize(1);
    nChannels = playbackSize(2);
    nFrames = playbackSize(3);

    expectedChannels = double(Resource.Parameters.numRcvChannels);
    if nChannels ~= expectedChannels
        error('RcvData channel count (%d) does not match numRcvChannels (%d).', ...
            int32(nChannels), int32(expectedChannels));
    end

    if nFrames < double(ReceiveSpec.nBuffers)
        error(['RcvData has %d frame(s), but the sequence expects at least %d. ' ...
               'Increase RcvData frames or reduce ReceiveSpec.nBuffers.'], ...
            int32(nFrames), int32(ReceiveSpec.nBuffers));
    end

    Resource.RcvBuffer(1).datatype = 'int16';
    Resource.RcvBuffer(1).rowsPerFrame = nRows;
    Resource.RcvBuffer(1).colsPerFrame = nChannels;
    Resource.RcvBuffer(1).numFrames = nFrames;
    for iReceive = 1:numel(Receive)
        Receive(iReceive).callMediaFunc = 0;
    end

    effusive.util.logMessage( ...
        ['Configured simulateMode=2 playback: rowsPerFrame=%d channels=%d ' ...
         'frames=%d nSamples=%d.'], ...
        int32(nRows), int32(nChannels), int32(nFrames), int32(ReceiveSpec.nSamples) ...
    );
end


function storageConfig = cfReadInitialStorageConfig(sharedMemoryNameCmd)
% Read the initial save configuration from the napari command channel.
%
% Parameters
% ----------
% sharedMemoryNameCmd : char
%     Shared-memory segment name for the napari command channel.
%
% Returns
% -------
% storageConfig : struct
%     Effective startup save configuration with `saveRF`,
%     `saveRFTimeTag`, `saveBF`, `savePDI`, and `initialized` fields.
%
% Notes
% -----
% The master save flag gates all per-modality save flags so startup mirrors
% the UI state exactly and does not initialize storage when saving is off.

    sharedMemoryCmd = py.multiprocessing.shared_memory.SharedMemory( ...
        name=sharedMemoryNameCmd, create=false ...
    );
    cmd = uint8(py.array.array('B', sharedMemoryCmd.buf));
    sharedMemoryCmd.close();

    saveMaster = logical(cmd(3));
    storageConfig = effusive.control.requestedStorageConfig( ...
        saveMaster, logical(cmd(29)), logical(cmd(30)), logical(cmd(31)), logical(cmd(32)) ...
    );
end


function cfMetaWrite(sharedMemoryName, nz, nx, zStartMm, zEndMm, xStartMm, xEndMm, runtimeFlags)
% Write image geometry fields to the cf_meta shared memory segment.
% Writes the first 36 bytes of the 96-byte cf_meta segment (little-endian);
% bytes 36:44 (`ensemble_time_s`, float64) stay zero-initialized here and
% are populated per frame by `publishProcessedFrame`.
%
% ```
% [0:8]   uint64  frame_counter  (keep at 0, incremented by publishProcessedFrame)
% [8:12]  int32   nz
% [12:16] int32   nx
% [16:20] float32 z_start_mm
% [20:24] float32 z_end_mm
% [24:28] float32 x_start_mm
% [28:32] float32 x_end_mm
% [32:36] uint32  runtime_flags (bit 0 = save active, bit 1 = freeze active,
%                 bit 2 = time tags checked)
% [36:44] float64 ensemble_time_s (zero here; set by publishProcessedFrame)
% ```

    sharedMemoryMeta = py.multiprocessing.shared_memory.SharedMemory( ...
        name=sharedMemoryName, create=false ...
    );

    metaBytes = [ ...
        typecast(uint64(0),          'uint8'), ...  % frame_counter (8 bytes)
        typecast(int32(nz),          'uint8'), ...  % nz            (4 bytes)
        typecast(int32(nx),          'uint8'), ...  % nx            (4 bytes)
        typecast(single(zStartMm),   'uint8'), ...  % z_start_mm    (4 bytes)
        typecast(single(zEndMm),     'uint8'), ...  % z_end_mm      (4 bytes)
        typecast(single(xStartMm),   'uint8'), ...  % x_start_mm    (4 bytes)
        typecast(single(xEndMm),     'uint8'), ...  % x_end_mm      (4 bytes)
        typecast(uint32(runtimeFlags), 'uint8') ... % runtime_flags (4 bytes)
    ];

    src = py.numpy.frombuffer(py.bytes(metaBytes), py.numpy.uint8);
    % On Windows, shared memory is page-aligned (4096 bytes) but we only need 36. Create
    % a view of exactly the right size to avoid shape mismatch.
    metaBuf = py.numpy.ndarray( ...
        py.tuple({int32(numel(metaBytes))}), ...
        dtype=py.numpy.uint8, buffer=sharedMemoryMeta.buf ...
    );
    py.numpy.copyto(metaBuf, src);
    % Release numpy views and force Python GC before closing (avoids BufferError: MATLAB
    % may hold internal refs to the numpy arrays even after explicit assignment to
    % py.None, so gc.collect() is required).
    metaBuf = py.None;  %#ok<NASGU>
    src = py.None;  %#ok<NASGU>
    py.gc.collect();
    sharedMemoryMeta.close();
end


function samplingMode = cfDefaultSamplingMode(probeName)
% Select probe-specific default sampling mode.
    if strcmp(probeName, 'L35-16vX')
        samplingMode = 'BS67BW';
    else
        samplingMode = 'BS100BW';
    end
end
